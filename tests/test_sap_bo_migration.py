#!/usr/bin/env python3
"""
SAP BO Migration Test Suite

Tests migration of SAP BO Universe files (.unx, .unv) and IDT projects (.blx, .dfx)
to Power BI TMDL format. Includes optional online PBIT compilation.

Usage:
    # Basic migration
    python tests/test_sap_bo_migration.py --input input/POC/universe.unv

    # Migration with online PBIT compilation
    python tests/test_sap_bo_migration.py --input input/POC/universe.unv --with-online-compile

    # Run all files in input/
    python tests/test_sap_bo_migration.py --verbose

    # With custom output
    python tests/test_sap_bo_migration.py --input input/POC/universe.unv --output test_output/my_run
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple

# Add parent to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from sap_bo_migrator import migrate_single_universe, migrate_crystal_report, MigrationResult
from sap_bo_migrator.config import Settings
from sap_bo_migrator.parsers import IdtProjectParser, parse_idt_directory
from sap_bo_migrator.generators import ModelGenerator, TmdlGenerator
from sap_bo_migrator.extractors import MetadataExtractor, ProjectStructureGenerator
from sap_bo_migrator.converters import DaxApiClient, DaxApiConfig
from sap_bo_migrator.common.logging_service import (
    sap_bo_logging_service,
    set_sap_bo_task_info,
    logging_helper,
)
from sap_bo_migrator.common.websocket_client import (
    send_sap_bo_progress,
    send_sap_bo_completion,
    send_conversion_progress,
)

# Import validation helpers
try:
    from sap_bo_migrator.validators import (
        validate_dax_references,
        validate_tmdl_directory,
        generate_tmdl_validation_report,
    )
    DAX_VALIDATOR_AVAILABLE = True
    TMDL_VALIDATOR_AVAILABLE = True
except ImportError:
    DAX_VALIDATOR_AVAILABLE = False
    TMDL_VALIDATOR_AVAILABLE = False

# Default online compile endpoint
DEFAULT_COMPILE_ENDPOINT = "https://pbi-tools-for-agents-production.up.railway.app"


def _strip_crystal_suffix(stem: str) -> str:
    """Normalize Crystal companion filenames to a shared base name."""
    return re.sub(
        r"\s+(crystal report|crystal|paginated)$",
        "",
        stem,
        flags=re.IGNORECASE,
    ).strip()


def _find_crystal_companion(input_path: Path) -> tuple[Path, Path]:
    """Resolve a Crystal `.rpt + .rdl` pair from either input file."""
    suffix = input_path.suffix.lower()
    if suffix not in {".rpt", ".rdl"}:
        raise ValueError(f"Not a Crystal report input: {input_path}")

    target_base = _strip_crystal_suffix(input_path.stem).casefold()
    rpt_match: Optional[Path] = input_path if suffix == ".rpt" else None
    rdl_match: Optional[Path] = input_path if suffix == ".rdl" else None

    for candidate in input_path.parent.iterdir():
        if candidate.suffix.lower() not in {".rpt", ".rdl"}:
            continue
        if _strip_crystal_suffix(candidate.stem).casefold() != target_base:
            continue
        if candidate.suffix.lower() == ".rpt":
            rpt_match = candidate
        elif candidate.suffix.lower() == ".rdl":
            rdl_match = candidate

    if rpt_match and rdl_match:
        return rpt_match, rdl_match

    raise FileNotFoundError(
        f"Could not resolve Crystal pair for {input_path.name}. "
        "Expected matching .rpt and .rdl files in the same directory."
    )


def _crystal_pair_name(rpt_path: Path, rdl_path: Path) -> str:
    """Return a display/output name for a Crystal report pair."""
    rpt_name = _strip_crystal_suffix(rpt_path.stem)
    rdl_name = _strip_crystal_suffix(rdl_path.stem)
    return rpt_name or rdl_name or rpt_path.stem


def _write_test_report(output_dir: Path, report_data: dict) -> tuple[Path, Path]:
    """Write a Markdown and JSON test report for a single migration run."""
    json_path = output_dir / "TEST_REPORT.json"
    markdown_path = output_dir / "TEST_REPORT.md"

    json_path.write_text(json.dumps(report_data, indent=2), encoding="utf-8")

    validations = report_data.get("validations", {})
    artifacts = report_data.get("artifacts", {})
    migration = report_data.get("migration", {})
    compile_info = report_data.get("compile", {})

    lines = [
        "# SAP BO Migration Test Report",
        "",
        f"**Generated:** {report_data.get('generated_at', '')}",
        f"**Universe:** {report_data.get('universe_name', '')}",
        "",
        "## Migration",
        "",
        f"- Status: {'SUCCESS' if migration.get('success') else 'FAILED'}",
        f"- Tables: {migration.get('tables_count', 0)}",
        f"- Columns: {migration.get('columns_count', 0)}",
        f"- Measures: {migration.get('measures_count', 0)}",
        f"- Relationships: {migration.get('relationships_count', 0)}",
        "",
        "## Compile",
        "",
        f"- Online Compile: {'SUCCESS' if compile_info.get('success') else 'SKIPPED' if compile_info.get('skipped') else 'FAILED'}",
    ]

    if compile_info.get("pbit_path"):
        lines.append(f"- PBIT: `{compile_info['pbit_path']}`")
    if compile_info.get("log_path"):
        lines.append(f"- Compile Log: `{compile_info['log_path']}`")
    lines.append("")

    if validations:
        lines.extend(["## Validation", ""])
        dax = validations.get("dax", {})
        if dax:
            lines.extend(
                [
                    "### DAX",
                    "",
                    f"- Status: {dax.get('status', 'unknown')}",
                    f"- Checked: {dax.get('checked', 0)}",
                    f"- Invalid: {dax.get('invalid', 0)}",
                    f"- Errors: {dax.get('errors', 0)}",
                    "",
                ]
            )
        tmdl = validations.get("tmdl", {})
        if tmdl:
            lines.extend(
                [
                    "### TMDL",
                    "",
                    f"- Status: {tmdl.get('status', 'unknown')}",
                    f"- Files Checked: {tmdl.get('files_checked', 0)}",
                    f"- Errors: {tmdl.get('errors', 0)}",
                    f"- Warnings: {tmdl.get('warnings', 0)}",
                    "",
                ]
            )

    if artifacts:
        lines.extend(["## Artifacts", ""])
        for label, path in sorted(artifacts.items()):
            if path:
                lines.append(f"- {label}: `{path}`")
        lines.append("")

    markdown_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return markdown_path, json_path


def compile_pbit_online(
    project_dir: str,
    endpoint: Optional[str] = None,
    timeout: int = 300,
    pbit_name: Optional[str] = None,
) -> Tuple[bool, str, Optional[str]]:
    """
    Compile a PbixProj folder to PBIT using the online compilation service.
    Downloads the compiled PBIT file to the project directory.

    Args:
        project_dir: Path to the project directory containing pbit/ folder
        endpoint: Optional custom endpoint URL for the online service
        timeout: Timeout in seconds for the compilation request
        pbit_name: Optional name for the output PBIT file (without extension)

    Returns:
        tuple: (success: bool, log_path: str, pbit_file_path: Optional[str])
    """
    try:
        project_path = Path(project_dir).resolve()
        if not (project_path / "pbit").exists():
            return False, f"PbixProj folder not found: {project_path / 'pbit'}", None

        print("[WEB] Compiling PBIT using online service...")
        print(f"   [DIR] Project path: {project_path}")

        # Locate the compile_pbit_online.py helper script
        helper_script = Path(__file__).parent.parent / "scripts" / "compile" / "compile_pbit_online.py"
        if not helper_script.exists():
            helper_script = Path(__file__).parent.parent / "compile_pbit_online.py"
        if not helper_script.exists():
            return False, f"Helper script not found: {helper_script}", None

        # Determine PBIT name from project directory if not provided
        if not pbit_name:
            pbit_name = project_path.name.replace(" ", "_").replace("-", "_")
            pbit_name = "".join(c for c in pbit_name if c.isalnum() or c == "_") or "output"

        # Prepare command to run the helper script
        cmd = [
            sys.executable,
            str(helper_script),
            "--project", str(project_path),
            "--name", pbit_name,
            "--timeout", str(timeout),
        ]

        if endpoint:
            cmd.extend(["--endpoint", endpoint])
            print(f"   [WEB] Endpoint: {endpoint}")

        log_path = project_path / "compile_online.log"
        cmd.extend(["--log", str(log_path)])

        print(f"   [LOG] PBIT name: {pbit_name}")
        print(f"   [LOG] Log file: {log_path}")
        print(f"   [TIME] Timeout: {timeout}s")
        print("   [GO] Starting online compilation...")
        print("   " + "=" * 50)

        # Run the helper script
        result = subprocess.run(cmd, text=True, timeout=timeout + 30)

        print("   " + "=" * 50)

        success = result.returncode == 0
        pbit_file_path = None

        if success:
            # Check if PBIT file was downloaded
            expected_pbit = project_path / f"{pbit_name}.pbit"
            if expected_pbit.exists():
                pbit_file_path = str(expected_pbit)
                print(f"   [OK] Online compilation successful!")
                print(f"   [FILE] PBIT file: {pbit_file_path}")
            else:
                print("   [OK] Online compilation successful (validation only)")
        else:
            print("   [FAIL] Online compilation failed!")

        return success, str(log_path), pbit_file_path

    except subprocess.TimeoutExpired:
        error_msg = f"Online compilation timed out after {timeout + 30} seconds"
        print(f"   [FAIL] {error_msg}")
        return False, error_msg, None
    except Exception as e:
        error_msg = f"Exception during online compilation: {str(e)}"
        print(f"   [FAIL] {error_msg}")
        return False, error_msg, None


class MigrationTestRunner:
    """Test runner for SAP BO migrations."""

    def __init__(
        self,
        input_dir: Optional[Path] = None,
        output_dir: Optional[Path] = None,
        compile_endpoint: str = DEFAULT_COMPILE_ENDPOINT,
        verbose: bool = False,
    ):
        self.input_dir = input_dir or Path(__file__).parent.parent / "input"
        self.output_dir = output_dir or Path(__file__).parent.parent / "test_output"
        self.compile_endpoint = compile_endpoint
        self.verbose = verbose

        # Ensure directories exist
        self.input_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)

        self.results: list[dict] = []

    def find_universe_files(self) -> list[Path]:
        """Find all .unx, .unv files and IDT project directories in input directory."""
        files = []

        # Find .unx and .unv files
        for ext in ["*.unx", "*.unv", "*.UNX", "*.UNV"]:
            files.extend(self.input_dir.glob(ext))
            files.extend(self.input_dir.glob(f"**/{ext}"))

        return sorted(set(files))

    def find_crystal_report_pairs(self) -> list[tuple[Path, Path]]:
        """Find Crystal report pairs (`.rpt + .rdl`) within the input directory."""
        pairs: dict[tuple[Path, str], dict[str, Path]] = {}

        for pattern in ("**/*.rpt", "**/*.RPT", "**/*.rdl", "**/*.RDL"):
            for file_path in self.input_dir.glob(pattern):
                if not file_path.is_file():
                    continue
                key = (file_path.parent.resolve(), _strip_crystal_suffix(file_path.stem).casefold())
                entry = pairs.setdefault(key, {})
                entry[file_path.suffix.lower()] = file_path

        matched_pairs = []
        for entry in pairs.values():
            rpt_file = entry.get(".rpt")
            rdl_file = entry.get(".rdl")
            if rpt_file and rdl_file:
                matched_pairs.append((rpt_file, rdl_file))

        return sorted(matched_pairs, key=lambda item: str(item[0]))

    def find_idt_projects(self) -> list[Path]:
        """Find IDT project directories containing .blx and .dfx files."""
        projects = []

        # Look for directories containing both .blx and .dfx files
        for blx_file in self.input_dir.glob("**/*.blx"):
            project_dir = blx_file.parent
            dfx_files = list(project_dir.glob("*.dfx"))
            if dfx_files and project_dir not in projects:
                projects.append(project_dir)

        return sorted(set(projects))

    def run_single_migration(
        self,
        input_file: Path,
        with_compile: bool = False,
        online_endpoint: Optional[str] = None,
    ) -> dict:
        """Run migration for a single universe file."""
        print(f"\n{'='*60}")
        print(f"Migrating: {input_file.name}")
        print(f"{'='*60}")

        # Create output directory for this file
        output_name = input_file.stem
        project_output = self.output_dir / output_name
        project_output.mkdir(parents=True, exist_ok=True)

        start_time = time.time()

        # Progress callback
        def progress_callback(phase: str, percent: int, message: str):
            if self.verbose:
                print(f"  [{percent:3d}%] {phase}: {message}")

        # Run migration
        try:
            result = migrate_single_universe(
                input_path=str(input_file),
                output_dir=str(project_output),
                progress_callback=progress_callback,
            )

            duration = time.time() - start_time

            test_result = {
                "file": str(input_file),
                "name": input_file.name,
                "success": result.success,
                "duration": duration,
                "tables_count": result.tables_count or 0,
                "measures_count": result.measures_count or 0,
                "relationships_count": result.relationships_count or 0,
                "warnings_count": len(result.warnings) if result.warnings else 0,
                "errors_count": len(result.errors) if result.errors else 0,
                "output_path": result.output_path,
                "generated_files": result.generated_files or [],
            }

            if result.success:
                print(f"  SUCCESS: {result.tables_count} tables, {result.measures_count} measures")

                # Online PBIT compilation
                if with_compile:
                    pbit_name = output_name.replace(" ", "_").replace("-", "_")
                    pbit_name = "".join(c for c in pbit_name if c.isalnum() or c == "_") or "output"

                    online_success, online_log, online_pbit = compile_pbit_online(
                        str(project_output),
                        endpoint=online_endpoint or self.compile_endpoint,
                        pbit_name=pbit_name,
                    )
                    test_result["compile_success"] = online_success
                    test_result["pbit_path"] = online_pbit
                    test_result["compile_log"] = online_log
            else:
                print(f"  FAILED: {result.errors}")
                for error in result.errors or []:
                    print(f"    - {error.message}")

            # Print warnings
            if result.warnings and self.verbose:
                print(f"  Warnings ({len(result.warnings)}):")
                for warning in result.warnings[:5]:
                    print(f"    - {warning.message}")

            return test_result

        except Exception as e:
            duration = time.time() - start_time
            print(f"  ERROR: {e}")
            return {
                "file": str(input_file),
                "name": input_file.name,
                "success": False,
                "duration": duration,
                "error": str(e),
            }

    def run_idt_project_migration(
        self,
        project_dir: Path,
        with_compile: bool = False,
        online_endpoint: Optional[str] = None,
    ) -> dict:
        """Run migration for an IDT project directory (BLX + DFX files)."""
        import uuid

        print(f"\n{'='*60}")
        print(f"Migrating IDT Project: {project_dir.name}")
        print(f"{'='*60}")

        # Create output directory structure
        output_name = project_dir.name
        project_output = self.output_dir / output_name

        # Generate task ID for progress tracking
        task_id = f"sap_bo_{uuid.uuid4().hex[:8]}"
        set_sap_bo_task_info(task_id, total_steps=12)

        # Log initial state
        logging_helper(
            f"Starting migration for IDT project: {output_name}",
            progress=0,
            message_type='info',
            universe_name=output_name,
            step_name="initialization",
            phase="parsing"
        )

        # Step 1: Create directory structure
        logging_helper("Creating directory structure", progress=0, phase="parsing", step_name="directory_setup")
        structure_generator = ProjectStructureGenerator(str(project_output))
        structure_generator.create_directory_structure()

        extracted_dir = structure_generator.extracted_dir
        pbit_dir = structure_generator.base_dir

        print(f"  Output: {project_output}")
        print(f"  Extracted: {extracted_dir}")
        print(f"  PBIT: {pbit_dir}")

        start_time = time.time()

        try:
            # Find BLX and DFX files
            logging_helper("Locating source files", progress=6, phase="parsing", step_name="file_discovery")
            blx_files = list(project_dir.glob("*.blx"))
            dfx_files = list(project_dir.glob("*.dfx"))

            if not blx_files and not dfx_files:
                raise ValueError(f"No BLX or DFX files found in {project_dir}")

            blx_path = str(blx_files[0]) if blx_files else None
            dfx_path = str(dfx_files[0]) if dfx_files else None

            print(f"  BLX: {blx_path}")
            print(f"  DFX: {dfx_path}")

            # Step 2: Initialize metadata extractor
            logging_helper("Initializing metadata extractor", progress=12, phase="parsing", step_name="extractor_init")
            extractor = MetadataExtractor(extracted_dir)

            # Copy source files to extracted folder
            if blx_path:
                extractor.save_source_file(Path(blx_path))
            if dfx_path:
                extractor.save_source_file(Path(dfx_path))

            # Step 3: Parse IDT project
            logging_helper("Parsing IDT project files", progress=18, phase="parsing", step_name="parsing_start")
            print("  Parsing IDT project...")
            parser = IdtProjectParser(blx_path=blx_path, dfx_path=dfx_path)
            universe = parser.parse()

            logging_helper(
                f"Parsed: {len(universe.tables)} tables, {len(universe.objects)} objects, {len(universe.joins)} joins",
                progress=25,
                phase="parsing",
                step_name="parsing_complete",
                tables_count=len(universe.tables),
                objects_count=len(universe.objects),
                joins_count=len(universe.joins)
            )
            print(f"  Parsed: {len(universe.tables)} tables, {len(universe.objects)} objects, {len(universe.joins)} joins")

            # Step 4: Save extracted metadata
            logging_helper("Saving extracted metadata", progress=31, phase="extraction", step_name="save_metadata")
            print("  Saving extracted metadata...")
            extractor.save_universe_metadata(universe)
            extractor.save_tables_metadata(universe.tables, universe.objects, universe.connection)
            logging_helper("Saved tables metadata", progress=37, phase="extraction", step_name="tables_saved")

            extractor.save_objects_metadata(universe.objects)
            logging_helper("Saved objects metadata", progress=43, phase="extraction", step_name="objects_saved")

            extractor.save_joins_metadata(universe.joins)
            if universe.connection:
                extractor.save_connection_metadata(universe.connection)

            # Save config
            extractor.save_config({
                "source_type": "idt_project",
                "blx_file": blx_path,
                "dfx_file": dfx_path,
                "model_name": output_name,
            })
            logging_helper("Extraction complete", progress=50, phase="extraction", step_name="extraction_complete")

            # Step 5: Generate Power BI model
            logging_helper("Starting conversion", progress=50, phase="conversion", step_name="model_generation_start")
            print("  Generating Power BI model...")

            dax_api_url = os.environ.get("DAX_API_URL", "http://localhost:8082/sap-bo")

            dax_api_client = None
            dax_config = DaxApiConfig(base_url=dax_api_url)
            dax_api_client = DaxApiClient(dax_config)
            if dax_api_client.is_available:
                print(f"  Using DAX API: {dax_api_url}")
            else:
                dax_api_client = None

            model_generator = ModelGenerator(
                dax_api_client=dax_api_client,
                config={"use_dax_api": dax_api_client is not None}
            )
            pbi_model = model_generator.generate(universe, model_name=output_name)

            total_measures = sum(len(t.measures) for t in pbi_model.tables)

            logging_helper(
                f"Conversion complete: {len(pbi_model.tables)} tables, {total_measures} measures",
                progress=75,
                phase="conversion",
                step_name="conversion_complete",
            )

            # Step 6: Save PBI model metadata
            logging_helper("Saving PBI model metadata", progress=78, phase="generation", step_name="save_pbi_metadata")
            extractor.save_pbi_model_metadata(pbi_model)
            extractor.save_pbi_tables_metadata(pbi_model.tables)
            if pbi_model.relationships:
                extractor.save_pbi_relationships_metadata(pbi_model.relationships)

            converted_measures = []
            for table in pbi_model.tables:
                for measure in table.measures:
                    converted_measures.append({
                        "table_name": table.name,
                        "name": measure.name,
                        "expression": measure.expression,
                    })
            extractor.save_conversion_mapping(universe.objects, converted_measures)

            # Step 7: Generate TMDL files
            logging_helper("Generating TMDL files", progress=85, phase="generation", step_name="tmdl_generation")
            print("  Generating TMDL files...")
            tmdl_generator = TmdlGenerator()
            generated_files = tmdl_generator.generate(pbi_model, str(project_output))

            logging_helper(
                f"Generated {len(generated_files)} TMDL files",
                progress=93,
                phase="generation",
                step_name="tmdl_complete",
            )

            duration = time.time() - start_time

            test_result = {
                "file": str(project_dir),
                "name": project_dir.name,
                "type": "idt_project",
                "success": True,
                "duration": duration,
                "tables_count": len(pbi_model.tables),
                "measures_count": sum(len(t.measures) for t in pbi_model.tables),
                "relationships_count": len(pbi_model.relationships),
                "warnings_count": len(parser.get_warnings()) + len(model_generator.get_warnings()),
                "errors_count": len(parser.get_errors()),
                "output_path": str(project_output),
                "extracted_path": str(extracted_dir),
                "pbit_path": str(pbit_dir),
                "generated_files": generated_files,
            }

            logging_helper(
                f"Migration successful: {test_result['tables_count']} tables, {test_result['measures_count']} measures",
                progress=100,
                phase="generation",
                step_name="migration_complete"
            )

            print(f"  SUCCESS: {test_result['tables_count']} tables, "
                  f"{test_result['measures_count']} measures, "
                  f"{len(generated_files)} files generated")

            send_sap_bo_completion(
                task_id=task_id,
                success=True,
                universe_name=output_name,
                output_files=generated_files,
                tables_count=test_result['tables_count'],
                measures_count=test_result['measures_count'],
                relationships_count=test_result['relationships_count']
            )

            # Step 8: Online PBIT compilation
            if with_compile:
                pbit_name = output_name.replace(" ", "_").replace("-", "_")
                pbit_name = "".join(c for c in pbit_name if c.isalnum() or c == "_") or "output"

                online_success, online_log, online_pbit = compile_pbit_online(
                    str(project_output),
                    endpoint=online_endpoint or self.compile_endpoint,
                    pbit_name=pbit_name,
                )
                test_result["compile_success"] = online_success
                test_result["compile_pbit_path"] = online_pbit
                test_result["compile_log"] = online_log

            return test_result

        except Exception as e:
            duration = time.time() - start_time
            print(f"  ERROR: {e}")

            logging_helper(
                f"Migration failed: {str(e)}",
                progress=None,
                message_type='error',
                phase="error",
                step_name="migration_failed"
            )

            import traceback
            if self.verbose:
                traceback.print_exc()
            return {
                "file": str(project_dir),
                "name": project_dir.name,
                "type": "idt_project",
                "success": False,
                "duration": duration,
                "error": str(e),
            }

    def run_crystal_report_migration(
        self,
        rpt_file: Path,
        rdl_file: Path,
        with_compile: bool = False,
        online_endpoint: Optional[str] = None,
    ) -> dict:
        """Run migration for a Crystal report pair."""
        pair_name = _crystal_pair_name(rpt_file, rdl_file)

        print(f"\n{'='*60}")
        print(f"Migrating Crystal Report: {pair_name}")
        print(f"{'='*60}")

        project_output = self.output_dir / pair_name
        project_output.mkdir(parents=True, exist_ok=True)

        start_time = time.time()

        def progress_callback(phase: str, percent: int, message: str):
            if self.verbose:
                print(f"  [{percent:3d}%] {phase}: {message}")

        try:
            result = migrate_crystal_report(
                rpt_path=str(rpt_file),
                rdl_path=str(rdl_file),
                output_dir=str(project_output),
                model_name=pair_name,
                progress_callback=progress_callback,
            )

            duration = time.time() - start_time
            test_result = {
                "file": f"{rpt_file}|{rdl_file}",
                "name": pair_name,
                "type": "crystal_report",
                "success": result.success,
                "duration": duration,
                "tables_count": result.tables_count or 0,
                "measures_count": result.measures_count or 0,
                "relationships_count": result.relationships_count or 0,
                "warnings_count": len(result.warnings) if result.warnings else 0,
                "errors_count": len(result.errors) if result.errors else 0,
                "output_path": result.output_path,
                "generated_files": result.generated_files or [],
            }

            if result.success:
                print(
                    f"  SUCCESS: {result.tables_count} tables, "
                    f"{result.measures_count} measures"
                )

                if with_compile:
                    pbit_name = pair_name.replace(" ", "_").replace("-", "_")
                    pbit_name = "".join(c for c in pbit_name if c.isalnum() or c == "_") or "output"

                    online_success, online_log, online_pbit = compile_pbit_online(
                        str(project_output),
                        endpoint=online_endpoint or self.compile_endpoint,
                        pbit_name=pbit_name,
                    )
                    test_result["compile_success"] = online_success
                    test_result["pbit_path"] = online_pbit
                    test_result["compile_log"] = online_log
            else:
                print(f"  FAILED: {result.errors}")
                for error in result.errors or []:
                    print(f"    - {error.message}")

            if result.warnings and self.verbose:
                print(f"  Warnings ({len(result.warnings)}):")
                for warning in result.warnings[:5]:
                    print(f"    - {warning.message}")

            return test_result

        except Exception as e:
            duration = time.time() - start_time
            print(f"  ERROR: {e}")
            return {
                "file": f"{rpt_file}|{rdl_file}",
                "name": pair_name,
                "type": "crystal_report",
                "success": False,
                "duration": duration,
                "error": str(e),
            }

    def run_all(
        self,
        with_compile: bool = False,
        online_endpoint: Optional[str] = None,
    ) -> list[dict]:
        """Run migration tests for all universe files and IDT projects."""
        files = self.find_universe_files()
        idt_projects = self.find_idt_projects()
        crystal_pairs = self.find_crystal_report_pairs()

        total_items = len(files) + len(idt_projects) + len(crystal_pairs)

        if total_items == 0:
            print(f"No universe files, IDT projects, or Crystal report pairs found in {self.input_dir}")
            print("Place .unx/.unv files, Crystal `.rpt + .rdl` pairs, or IDT project folders (with .blx/.dfx) in the input directory.")
            return []

        print(
            f"Found {len(files)} universe file(s), "
            f"{len(idt_projects)} IDT project(s), "
            f"and {len(crystal_pairs)} Crystal report pair(s)"
        )

        # Process universe files
        for file in files:
            result = self.run_single_migration(file, with_compile, online_endpoint)
            self.results.append(result)

        # Process IDT projects
        for project_dir in idt_projects:
            result = self.run_idt_project_migration(project_dir, with_compile, online_endpoint)
            self.results.append(result)

        # Process Crystal report pairs
        for rpt_file, rdl_file in crystal_pairs:
            result = self.run_crystal_report_migration(rpt_file, rdl_file, with_compile, online_endpoint)
            self.results.append(result)

        return self.results

    def generate_report(self) -> str:
        """Generate test report."""
        report_lines = [
            "=" * 60,
            "SAP BO Migration Test Report",
            f"Generated: {datetime.now().isoformat()}",
            "=" * 60,
            "",
        ]

        total = len(self.results)
        success = sum(1 for r in self.results if r.get("success"))
        failed = total - success

        report_lines.append(f"Total: {total}, Success: {success}, Failed: {failed}")
        report_lines.append("")

        for result in self.results:
            status = "SUCCESS" if result.get("success") else "FAILED"
            report_lines.append(f"[{status}] {result.get('name')}")
            report_lines.append(f"  Duration: {result.get('duration', 0):.2f}s")
            if result.get("success"):
                report_lines.append(f"  Tables: {result.get('tables_count', 0)}")
                report_lines.append(f"  Measures: {result.get('measures_count', 0)}")
                report_lines.append(f"  Relationships: {result.get('relationships_count', 0)}")
                if result.get("compile_success"):
                    report_lines.append(f"  PBIT: {result.get('pbit_path') or result.get('compile_pbit_path')}")
                elif result.get("compile_success") is False:
                    report_lines.append(f"  PBIT Compile: FAILED")
            else:
                report_lines.append(f"  Error: {result.get('error', 'Unknown')}")
            report_lines.append("")

        report = "\n".join(report_lines)

        # Save report
        report_path = self.output_dir / "TEST_REPORT.txt"
        report_path.write_text(report)

        # Save JSON report
        json_path = self.output_dir / "test_report.json"
        json_path.write_text(json.dumps(self.results, indent=2))

        print(f"\nReport saved to: {report_path}")

        return report


def test_single_universe(
    input_file: str,
    output_dir: Optional[str] = None,
    with_compile: bool = False,
    online_endpoint: Optional[str] = None,
    verbose: bool = False,
):
    """
    Test a single SAP BO universe migration with optional PBIT compilation.

    Args:
        input_file: Path to the universe file (.unx or .unv)
        output_dir: Output directory (default: test_output/{universe_name})
        with_compile: Whether to compile PBIT online after migration
        online_endpoint: Optional custom endpoint for online compilation
        verbose: Show verbose output
    """
    input_path = Path(input_file)
    if not input_path.exists():
        print(f"[FAIL] Input file not found: {input_file}")
        return False

    universe_name = input_path.stem
    if output_dir is None:
        output_dir = f"test_output/{universe_name}"

    print("=" * 80)
    print("SAP BO UNIVERSE MIGRATION TEST")
    print("=" * 80)
    print(f"Universe: {universe_name}")
    print(f"Input file: {input_file}")
    print(f"Output directory: {output_dir}")
    print()

    # Create output directory
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    # Progress callback
    def progress_callback(phase: str, percent: int, message: str):
        if verbose:
            print(f"  [{percent:3d}%] {phase}: {message}")

    # Step 1: Run migration
    print("[..] Starting SAP BO universe migration...")
    migration_success = False
    migration_error = ""
    result = None

    try:
        result = migrate_single_universe(
            input_path=str(input_file),
            output_dir=str(output_dir),
            progress_callback=progress_callback,
        )
        migration_success = result.success

        if migration_success:
            print(f"[OK] Migration completed successfully!")
            print(f"  Tables: {result.tables_count}")
            print(f"  Measures: {result.measures_count}")
            print(f"  Relationships: {result.relationships_count}")
        else:
            print("[FAIL] Migration failed!")
            for error in result.errors or []:
                print(f"  - {error.message}")

    except Exception as e:
        migration_success = False
        migration_error = str(e)
        print(f"[FAIL] Migration failed with exception: {migration_error}")

    # Step 2: Check generated files
    generated_files = []
    if migration_success:
        print("\n[DIR] Checking generated files...")
        pbit_dir = Path(output_dir) / "pbit"

        if pbit_dir.exists():
            for item in pbit_dir.rglob("*"):
                if item.is_file() and not item.name.startswith('.'):
                    generated_files.append(str(item.relative_to(pbit_dir)))

        print(f"  Total files generated: {len(generated_files)}")

    # Step 3: Online PBIT compilation
    online_success = False
    online_log_path = ""
    online_pbit_file = None

    if with_compile and migration_success:
        print("\n[WEB] Compiling PBIT with online service...")
        project_dir = Path(output_dir)
        pbit_dir = project_dir / "pbit"

        if pbit_dir.exists() and pbit_dir.is_dir():
            pbit_name = universe_name.replace(" ", "_").replace("-", "_")
            pbit_name = "".join(c for c in pbit_name if c.isalnum() or c == "_") or "output"

            online_success, online_log_path, online_pbit_file = compile_pbit_online(
                str(project_dir),
                endpoint=online_endpoint,
                pbit_name=pbit_name,
            )
            if online_success:
                print("[OK] Online PBIT compilation successful!")
                if online_pbit_file:
                    print(f"[FILE] PBIT File: {online_pbit_file}")
                    pbit_path = Path(online_pbit_file)
                    if pbit_path.exists():
                        file_size = pbit_path.stat().st_size
                        print(f"[INFO] File size: {file_size:,} bytes ({file_size/1024/1024:.2f} MB)")
                        print(f"[OK] Ready to open in Power BI Desktop!")
            else:
                print("[FAIL] Online PBIT compilation failed!")
                if online_log_path and not online_log_path.startswith("Exception"):
                    print(f"[LOG] Check log: {online_log_path}")
        else:
            print("[FAIL] Could not find pbit/ directory for compilation")
    elif not with_compile and migration_success:
        print("\n[SKIP] Skipping PBIT compilation")
        print("  Tip: Use --with-online-compile to compile PBIT online")

    # Step 4: TMDL Validation
    dax_validation_success = True
    dax_invalid_count = 0
    dax_validation_error_count = 0
    dax_report_path = None
    tmdl_validation_success = True
    tmdl_error_count = 0
    tmdl_warning_count = 0
    tmdl_files_checked = 0
    tmdl_report_path = None

    if migration_success and DAX_VALIDATOR_AVAILABLE:
        print("\n[CHECK] Validating migrated DAX calculations...")
        extracted_dir = Path(output_dir) / "extracted"
        dax_report_path = Path(output_dir) / "DAX_VALIDATION_REPORT.md"

        if extracted_dir.exists():
            try:
                dax_validation_success, dax_results, _ = validate_dax_references(extracted_dir, dax_report_path)
                dax_invalid_count = sum(1 for result in dax_results if not result.is_valid and not result.error)
                dax_validation_error_count = sum(1 for result in dax_results if result.error)

                if dax_validation_success:
                    print(f"[OK] DAX validation passed: {len(dax_results)} calculations checked")
                else:
                    print(
                        f"[WARN] DAX validation: {dax_invalid_count} invalid, "
                        f"{dax_validation_error_count} validator errors"
                    )
                    print(f"[LOG] Report: {dax_report_path}")
            except Exception as e:
                dax_validation_success = False
                dax_validation_error_count += 1
                print(f"[WARN] DAX validation error: {e}")

    if migration_success and TMDL_VALIDATOR_AVAILABLE:
        print("\n[CHECK] Validating TMDL files...")
        model_dir = Path(output_dir) / "pbit" / "Model"

        if model_dir.exists():
            try:
                tmdl_result = validate_tmdl_directory(model_dir)
                tmdl_error_count = sum(1 for issue in tmdl_result.issues if issue.severity == "error")
                tmdl_warning_count = sum(1 for issue in tmdl_result.issues if issue.severity == "warning")
                tmdl_files_checked = tmdl_result.files_checked
                tmdl_validation_success = tmdl_result.is_valid

                tmdl_report_path = Path(output_dir) / "TMDL_VALIDATION_REPORT.md"
                generate_tmdl_validation_report(tmdl_result, tmdl_report_path)

                if tmdl_result.is_valid:
                    print(f"[OK] TMDL validation passed: {tmdl_result.files_checked} files checked")
                else:
                    print(f"[WARN] TMDL validation: {tmdl_error_count} errors, {tmdl_warning_count} warnings")
                    print(f"[LOG] Report: {tmdl_report_path}")
            except Exception as e:
                print(f"[WARN] TMDL validation error: {e}")

    migration_summary_md = Path(output_dir) / "MIGRATION_SUMMARY.md"
    migration_summary_json = Path(output_dir) / "MIGRATION_SUMMARY.json"
    joins_notes_path = Path(output_dir) / "joins_notes.txt"
    calculations_path = Path(output_dir) / "extracted" / "calculations.json"
    calculations_count = 0
    if migration_success and calculations_path.exists():
        calculations_count = len(json.loads(calculations_path.read_text(encoding="utf-8")).get("calculations", []))

    if migration_success and DAX_VALIDATOR_AVAILABLE:
        dax_status = "passed" if dax_validation_success else "issues_found"
    elif migration_success:
        dax_status = "skipped"
    else:
        dax_status = "not_run"

    if migration_success and TMDL_VALIDATOR_AVAILABLE:
        tmdl_status = "passed" if tmdl_validation_success else "issues_found"
    elif migration_success:
        tmdl_status = "skipped"
    else:
        tmdl_status = "not_run"

    report_data = {
        "generated_at": datetime.now().isoformat(),
        "universe_name": universe_name,
        "migration": {
            "success": migration_success,
            "tables_count": result.tables_count if result and migration_success else 0,
            "columns_count": result.columns_count if result and migration_success else 0,
            "measures_count": result.measures_count if result and migration_success else 0,
            "relationships_count": result.relationships_count if result and migration_success else 0,
            "generated_files_count": len(result.generated_files or []) if result else 0,
        },
        "compile": {
            "success": online_success,
            "skipped": migration_success and not with_compile,
            "pbit_path": online_pbit_file,
            "log_path": online_log_path,
        },
        "validations": {
            "dax": {
                "status": dax_status,
                "checked": calculations_count,
                "invalid": dax_invalid_count,
                "errors": dax_validation_error_count,
                "report_path": str(dax_report_path) if dax_report_path and dax_report_path.exists() else "",
            },
            "tmdl": {
                "status": tmdl_status,
                "files_checked": tmdl_files_checked,
                "errors": tmdl_error_count,
                "warnings": tmdl_warning_count,
                "report_path": str(tmdl_report_path) if tmdl_report_path and tmdl_report_path.exists() else "",
            },
        },
        "artifacts": {
            "migration_summary_md": str(migration_summary_md) if migration_summary_md.exists() else "",
            "migration_summary_json": str(migration_summary_json) if migration_summary_json.exists() else "",
            "joins_notes": str(joins_notes_path) if joins_notes_path.exists() else "",
            "dax_validation_report": str(dax_report_path) if dax_report_path and dax_report_path.exists() else "",
            "tmdl_validation_report": str(tmdl_report_path) if tmdl_report_path and tmdl_report_path.exists() else "",
            "pbit_file": str(online_pbit_file) if online_pbit_file else "",
            "output_dir": str(Path(output_dir).resolve()),
        },
    }
    test_report_md, test_report_json = _write_test_report(Path(output_dir), report_data)

    # Summary
    print("\n" + "=" * 80)
    print("SAP BO MIGRATION TEST SUMMARY")
    print("=" * 80)
    print(f"Universe: {universe_name}")
    print(f"Migration: {'[OK] SUCCESS' if migration_success else '[FAIL] FAILED'}")
    if result and migration_success:
        print(f"  Tables: {result.tables_count}, Measures: {result.measures_count}, Relationships: {result.relationships_count}")
    if with_compile:
        print(f"Online PBIT Compilation: {'[OK] SUCCESS' if online_success else '[FAIL] FAILED'}")
        if online_pbit_file:
            print(f"  PBIT File: {online_pbit_file}")
    if DAX_VALIDATOR_AVAILABLE and migration_success:
        print(f"DAX Validation: {'[OK] PASSED' if dax_validation_success else '[WARN] ISSUES FOUND'}")
    if TMDL_VALIDATOR_AVAILABLE and migration_success:
        print(f"TMDL Validation: {'[OK] PASSED' if tmdl_validation_success else '[WARN] ISSUES FOUND'}")
    print(f"Test Report: {test_report_md}")
    print(f"Output Directory: {output_dir}")
    if migration_error:
        print(f"Error: {migration_error}")
    print("=" * 80)

    return {
        "success": migration_success,
        "migration_success": migration_success,
        "output_dir": output_dir,
        "online_success": online_success,
        "online_pbit_file": online_pbit_file,
        "dax_validation_success": dax_validation_success,
        "dax_invalid_count": dax_invalid_count,
        "dax_validation_error_count": dax_validation_error_count,
        "tmdl_validation_success": tmdl_validation_success,
        "tmdl_error_count": tmdl_error_count,
        "test_report_md": str(test_report_md),
        "test_report_json": str(test_report_json),
    }


def test_single_crystal_report(
    input_file: str,
    output_dir: Optional[str] = None,
    with_compile: bool = False,
    online_endpoint: Optional[str] = None,
    verbose: bool = False,
):
    """
    Test a single Crystal report migration with optional PBIT compilation.

    Args:
        input_file: Path to either the `.rpt` or `.rdl` file
        output_dir: Output directory (default: test_output/{report_name})
        with_compile: Whether to compile PBIT online after migration
        online_endpoint: Optional custom endpoint for online compilation
        verbose: Show verbose output
    """
    input_path = Path(input_file)
    if not input_path.exists():
        print(f"[FAIL] Input file not found: {input_file}")
        return False

    try:
        rpt_path, rdl_path = _find_crystal_companion(input_path)
    except Exception as exc:
        print(f"[FAIL] {exc}")
        return False

    report_name = _crystal_pair_name(rpt_path, rdl_path)
    if output_dir is None:
        output_dir = f"test_output/{report_name}"

    print("=" * 80)
    print("CRYSTAL REPORT MIGRATION TEST")
    print("=" * 80)
    print(f"Report: {report_name}")
    print(f"RPT file: {rpt_path}")
    print(f"RDL file: {rdl_path}")
    print(f"Output directory: {output_dir}")
    print()

    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    def progress_callback(phase: str, percent: int, message: str):
        if verbose:
            print(f"  [{percent:3d}%] {phase}: {message}")

    print("[..] Starting Crystal report migration...")
    migration_success = False
    migration_error = ""
    result = None

    try:
        result = migrate_crystal_report(
            rpt_path=str(rpt_path),
            rdl_path=str(rdl_path),
            output_dir=str(output_dir),
            model_name=report_name,
            progress_callback=progress_callback,
        )
        migration_success = result.success

        if migration_success:
            print("[OK] Migration completed successfully!")
            print(f"  Tables: {result.tables_count}")
            print(f"  Measures: {result.measures_count}")
            print(f"  Relationships: {result.relationships_count}")
        else:
            print("[FAIL] Migration failed!")
            for error in result.errors or []:
                print(f"  - {error.message}")

    except Exception as e:
        migration_success = False
        migration_error = str(e)
        print(f"[FAIL] Migration failed with exception: {migration_error}")

    generated_files = []
    if migration_success:
        print("\n[DIR] Checking generated files...")
        pbit_dir = Path(output_dir) / "pbit"

        if pbit_dir.exists():
            for item in pbit_dir.rglob("*"):
                if item.is_file() and not item.name.startswith('.'):
                    generated_files.append(str(item.relative_to(pbit_dir)))

        print(f"  Total files generated: {len(generated_files)}")

    online_success = False
    online_log_path = ""
    online_pbit_file = None

    if with_compile and migration_success:
        print("\n[WEB] Compiling PBIT with online service...")
        project_dir = Path(output_dir)
        pbit_dir = project_dir / "pbit"

        if pbit_dir.exists() and pbit_dir.is_dir():
            pbit_name = report_name.replace(" ", "_").replace("-", "_")
            pbit_name = "".join(c for c in pbit_name if c.isalnum() or c == "_") or "output"

            online_success, online_log_path, online_pbit_file = compile_pbit_online(
                str(project_dir),
                endpoint=online_endpoint,
                pbit_name=pbit_name,
            )
            if online_success:
                print("[OK] Online PBIT compilation successful!")
                if online_pbit_file:
                    print(f"[FILE] PBIT File: {online_pbit_file}")
            else:
                print("[FAIL] Online PBIT compilation failed!")
                if online_log_path and not online_log_path.startswith("Exception"):
                    print(f"[LOG] Check log: {online_log_path}")
        else:
            print("[FAIL] Could not find pbit/ directory for compilation")
    elif not with_compile and migration_success:
        print("\n[SKIP] Skipping PBIT compilation")
        print("  Tip: Use --with-online-compile to compile PBIT online")

    if migration_success and DAX_VALIDATOR_AVAILABLE:
        print("\n[CHECK] Validating migrated DAX calculations...")
        extracted_dir = Path(output_dir) / "extracted"
        dax_report_path = Path(output_dir) / "DAX_VALIDATION_REPORT.md"
        if extracted_dir.exists():
            try:
                dax_validation_success, dax_results, _ = validate_dax_references(extracted_dir, dax_report_path)
                dax_invalid_count = sum(1 for validation in dax_results if not validation.is_valid and not validation.error)
                dax_validation_error_count = sum(1 for validation in dax_results if validation.error)
                if dax_validation_success:
                    print(f"[OK] DAX validation passed: {len(dax_results)} calculations checked")
                else:
                    print(
                        f"[WARN] DAX validation: {dax_invalid_count} invalid, "
                        f"{dax_validation_error_count} validator errors"
                    )
                    print(f"[LOG] Report: {dax_report_path}")
            except Exception as e:
                print(f"[WARN] DAX validation error: {e}")

    if migration_success and TMDL_VALIDATOR_AVAILABLE:
        print("\n[CHECK] Validating TMDL files...")
        model_dir = Path(output_dir) / "pbit" / "Model"
        if model_dir.exists():
            try:
                tmdl_result = validate_tmdl_directory(model_dir)
                tmdl_report_path = Path(output_dir) / "TMDL_VALIDATION_REPORT.md"
                generate_tmdl_validation_report(tmdl_result, tmdl_report_path)
                if tmdl_result.is_valid:
                    print(f"[OK] TMDL validation passed: {tmdl_result.files_checked} files checked")
                else:
                    tmdl_error_count = sum(1 for issue in tmdl_result.issues if issue.severity == "error")
                    tmdl_warning_count = sum(1 for issue in tmdl_result.issues if issue.severity == "warning")
                    print(f"[WARN] TMDL validation: {tmdl_error_count} errors, {tmdl_warning_count} warnings")
                    print(f"[LOG] Report: {tmdl_report_path}")
            except Exception as e:
                print(f"[WARN] TMDL validation error: {e}")

    print("\n" + "=" * 80)
    print("CRYSTAL REPORT MIGRATION TEST SUMMARY")
    print("=" * 80)
    print(f"Report: {report_name}")
    print(f"Migration: {'[OK] SUCCESS' if migration_success else '[FAIL] FAILED'}")
    if result and migration_success:
        print(f"  Tables: {result.tables_count}, Measures: {result.measures_count}, Relationships: {result.relationships_count}")
    if with_compile:
        print(f"Online PBIT Compilation: {'[OK] SUCCESS' if online_success else '[FAIL] FAILED'}")
        if online_pbit_file:
            print(f"  PBIT File: {online_pbit_file}")
    print(f"Output Directory: {output_dir}")
    if migration_error:
        print(f"Error: {migration_error}")
    print("=" * 80)

    return {
        "success": migration_success,
        "migration_success": migration_success,
        "output_dir": output_dir,
        "online_success": online_success,
        "online_pbit_file": online_pbit_file,
    }


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="SAP BO Migration Test Suite",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Basic migration
  python tests/test_sap_bo_migration.py --input input/POC/universe.unv

  # Migration with online PBIT compilation
  python tests/test_sap_bo_migration.py --input input/POC/universe.unv --with-online-compile

  # Run all files in input/
  python tests/test_sap_bo_migration.py --verbose

  # Run all with PBIT compilation
  python tests/test_sap_bo_migration.py --with-online-compile --verbose

Compilation:
  Online compilation (--with-online-compile)
    - Compiles TMDL to PBIT on remote service
    - Downloads .pbit file ready for Power BI Desktop
    - No Docker required
        """
    )
    parser.add_argument("--input", "-i", help="Input universe file or directory")
    parser.add_argument("--output", "-o", help="Output directory")
    parser.add_argument("--with-online-compile", action="store_true", default=False,
                        help="Compile PBIT using online service after migration")
    parser.add_argument("--online-endpoint", default=None,
                        help="Override online compile service endpoint URL")
    parser.add_argument("--compile", action="store_true", help="Alias for --with-online-compile")
    parser.add_argument("--endpoint", default=DEFAULT_COMPILE_ENDPOINT, help="Compile endpoint URL")
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")

    args = parser.parse_args()

    # --compile is an alias for --with-online-compile
    with_compile = args.with_online_compile or args.compile
    online_endpoint = args.online_endpoint or (args.endpoint if with_compile else None)

    # Determine input
    if args.input:
        input_path = Path(args.input)
        if input_path.is_file():
            if input_path.suffix.lower() in {".rpt", ".rdl"}:
                test_single_crystal_report(
                    input_file=str(input_path),
                    output_dir=args.output,
                    with_compile=with_compile,
                    online_endpoint=online_endpoint,
                    verbose=args.verbose,
                )
            else:
                # Single file - use test_single_universe for richer output
                test_single_universe(
                    input_file=str(input_path),
                    output_dir=args.output,
                    with_compile=with_compile,
                    online_endpoint=online_endpoint,
                    verbose=args.verbose,
                )
            return
        else:
            runner = MigrationTestRunner(
                input_dir=input_path,
                output_dir=Path(args.output) if args.output else None,
                compile_endpoint=args.endpoint,
                verbose=args.verbose,
            )
            runner.run_all(with_compile, online_endpoint)
    else:
        runner = MigrationTestRunner(
            output_dir=Path(args.output) if args.output else None,
            compile_endpoint=args.endpoint,
            verbose=args.verbose,
        )
        runner.run_all(with_compile, online_endpoint)

    # Generate report
    report = runner.generate_report()
    print(report)

    # Exit with error code if any failures
    if any(not r.get("success") for r in runner.results):
        sys.exit(1)


if __name__ == "__main__":
    main()
