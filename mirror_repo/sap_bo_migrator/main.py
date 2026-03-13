"""
Main entry point for SAP BO to Power BI migration.

Provides the primary API for migrating SAP BusinessObjects
Universe files to Power BI TMDL format.
"""

import json
import os
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Optional, Callable, BinaryIO, Union

from .models import (
    BoUniverse,
    PbiModel,
    MigrationResult,
    MigrationError,
    MigrationWarning,
)
from .parsers import (
    UnxParser,
    UnvParser,
    UnvBinaryParser,
    CrystalReportParser,
    BaseUniverseParser,
    IdtProjectParser,
)
from .converters import ExpressionConverter, DaxApiClient, DaxApiConfig
from .generators import ModelGenerator, TmdlGenerator
from .extractors import MetadataExtractor
from .helpers import CalculationSynchronizer
from .config import Settings, load_settings
from .common.calculation_utils import is_actual_calculation
from .common.log_utils import log_info, log_warning, log_error, log_debug
from .common.logging_service import LoggingService
from .validators import (
    validate_dax_references,
    validate_tmdl_directory,
    generate_tmdl_validation_report,
)
from .common.websocket_client import (
    logging_helper,
    send_sap_bo_completion,
    send_sap_bo_error,
    set_task_info as set_websocket_task_info,
)


class SapBoMigrator:
    """
    Main orchestrator for SAP BO to Power BI migration.

    Coordinates the parse -> convert -> generate pipeline.
    """

    def __init__(
        self,
        settings: Optional[Settings] = None,
        progress_callback: Optional[Callable[[str, int, str], None]] = None,
        llm_client: Optional[object] = None,
    ):
        """
        Initialize the migrator.

        Args:
            settings: Configuration settings
            progress_callback: Callback function for progress updates
                              (phase: str, percent: int, message: str)
            llm_client: Optional LLM client for complex conversions
        """
        self.settings = settings or load_settings()
        self.llm_client = llm_client
        self.progress_callback = progress_callback

        # Initialize logging service
        self.logger = LoggingService(
            job_id=self.settings.job_id,
            callback=progress_callback,
        )
        if self.settings.job_id:
            set_websocket_task_info(self.settings.job_id, total_steps=13)

        # Initialize components
        self._init_components()

    def _emit_progress(
        self,
        message: str,
        *,
        progress: int,
        phase: str,
        step_name: Optional[str] = None,
        universe_name: Optional[str] = None,
        message_type: str = "info",
        options: Optional[dict] = None,
    ) -> None:
        """Emit Tableau-style websocket progress plus optional callback updates."""
        logging_helper(
            message,
            progress=progress,
            message_type=message_type,
            universe_name=universe_name,
            step_name=step_name,
            phase=phase,
            options=options,
        )
        if self.progress_callback:
            try:
                self.progress_callback(phase, progress, message)
            except Exception as exc:
                log_warning(f"Progress callback failed: {exc}")

    def _emit_completion(
        self,
        *,
        success: bool,
        universe_name: str,
        output_files: list[str],
        tables_count: int,
        measures_count: int,
        relationships_count: int,
    ) -> None:
        """Emit the final websocket completion event when a task id exists."""
        if not self.settings.job_id:
            return
        send_sap_bo_completion(
            task_id=self.settings.job_id,
            success=success,
            universe_name=universe_name,
            output_files=output_files,
            tables_count=tables_count,
            measures_count=measures_count,
            relationships_count=relationships_count,
        )

    def _emit_error(self, error_message: str, universe_name: Optional[str] = None) -> None:
        """Emit websocket error details when a task id exists."""
        if self.settings.job_id:
            send_sap_bo_error(
                task_id=self.settings.job_id,
                error_message=error_message,
                error_type="MIGRATION_FAILED",
                universe_name=universe_name,
            )

    def _init_components(self) -> None:
        """Initialize migration components."""
        config_dict = self.settings.to_dict()
        converter_config = config_dict.get("converter", {})

        # Initialize DAX API client if enabled
        self.dax_api_client = None
        if self.settings.converter.use_dax_api:
            log_info("Initializing DAX API client for AI-powered conversion")
            api_config = DaxApiConfig(
                base_url=self.settings.converter.dax_api_url,
                timeout=self.settings.converter.dax_api_timeout,
                use_rag=self.settings.converter.use_rag,
            )
            self.dax_api_client = DaxApiClient(api_config)

            # Check API availability
            if self.dax_api_client.check_availability():
                log_info("DAX API available - using AI-powered conversion")
            else:
                log_warning("DAX API not available - falling back to rule-based conversion")
                self.dax_api_client = None

        # Expression converter
        self.expression_converter = ExpressionConverter(
            llm_client=self.llm_client,
            config=converter_config,
            dax_api_client=self.dax_api_client,
        )

        # Model generator
        self.model_generator = ModelGenerator(
            llm_client=self.llm_client,
            config=config_dict,
            dax_api_client=self.dax_api_client,
        )

        # TMDL generator
        self.tmdl_generator = TmdlGenerator(
            output_encoding=self.settings.output.output_encoding,
        )

    def migrate(
        self,
        input_path: Union[str, Path, BinaryIO],
        output_dir: Union[str, Path],
        model_name: Optional[str] = None,
    ) -> MigrationResult:
        """
        Perform full migration from SAP BO universe to Power BI TMDL.

        Args:
            input_path: Path to SAP BO universe file or file-like object
            output_dir: Output directory for TMDL files
            model_name: Optional name for the Power BI model

        Returns:
            MigrationResult with status, output path, and any warnings/errors
        """
        start_time = time.time()
        errors: list[MigrationError] = []
        warnings: list[MigrationWarning] = []

        try:
            # Phase 1: Parse input file
            self._emit_progress(
                "Starting migration",
                progress=0,
                phase="parsing",
                step_name="initialization",
            )
            universe = self._parse_input(input_path)
            self._emit_progress(
                f"Parsed universe: {universe.name}",
                progress=25,
                phase="parsing",
                step_name="parse_complete",
                universe_name=universe.name,
            )

            # Phase 2: Extract and analyze
            self._emit_progress(
                "Analyzing universe structure",
                progress=25,
                phase="extraction",
                step_name="analyze_universe",
                universe_name=universe.name,
            )
            self._analyze_universe(universe)

            # Initialize metadata extractor and save extracted content
            output_path = Path(output_dir)
            extracted_dir = output_path / "extracted"
            extracted_dir.mkdir(parents=True, exist_ok=True)

            extractor = MetadataExtractor(str(extracted_dir))

            # Copy source file to extracted folder
            if isinstance(input_path, (str, Path)):
                extractor.save_source_file(Path(input_path))

            # Save extracted metadata to JSON files
            self._emit_progress(
                "Saving extracted metadata",
                progress=31,
                phase="extraction",
                step_name="save_metadata",
                universe_name=universe.name,
            )
            extractor.save_universe_metadata(universe)
            extractor.save_tables_metadata(universe.tables, universe.objects, universe.connection)
            self._emit_progress(
                "Saved tables metadata",
                progress=37,
                phase="extraction",
                step_name="tables_saved",
                universe_name=universe.name,
            )
            extractor.save_objects_metadata(universe.objects)
            self._emit_progress(
                "Saved objects metadata",
                progress=43,
                phase="extraction",
                step_name="objects_saved",
                universe_name=universe.name,
            )
            extractor.save_filters_metadata(universe.filters)
            extractor.save_joins_metadata(universe.joins)
            if universe.connection:
                extractor.save_connection_metadata(universe.connection)

            # Save config
            source_file = str(input_path) if isinstance(input_path, (str, Path)) else "stream"
            source_type = _determine_single_file_source_type(input_path)
            extractor.save_config({
                "source_type": source_type,
                "source_file": source_file,
                "model_name": model_name,
            })

            self._emit_progress(
                "Extraction complete",
                progress=50,
                phase="extraction",
                step_name="extraction_complete",
                universe_name=universe.name,
            )

            # Phase 3: Convert to Power BI model
            self._emit_progress(
                "Starting conversion",
                progress=50,
                phase="conversion",
                step_name="model_generation_start",
                universe_name=universe.name,
            )
            pbi_model = self.model_generator.generate(
                universe,
                model_name=model_name,
            )
            warnings.extend(self.model_generator.get_warnings())

            # Save PBI model metadata to extracted folder
            self._emit_progress(
                "Saving PBI model metadata",
                progress=78,
                phase="generation",
                step_name="save_pbi_metadata",
                universe_name=universe.name,
            )
            extractor.save_pbi_model_metadata(pbi_model)
            extractor.save_pbi_tables_metadata(pbi_model.tables)
            if pbi_model.relationships:
                extractor.save_pbi_relationships_metadata(pbi_model.relationships)

            converted_calculations = self.model_generator.get_converted_calculations()
            if not converted_calculations:
                converted_calculations = self._collect_converted_calculations(pbi_model)
            extractor.save_conversion_mapping(
                universe.objects,
                converted_calculations,
            )
            mapping_stats = _load_calculation_mapping_stats(extracted_dir)
            self._emit_progress(
                "Syncing calculations to extracted tables",
                progress=81,
                phase="generation",
                step_name="sync_calculations",
                universe_name=universe.name,
            )
            sync_stats = CalculationSynchronizer().sync_calculations_to_tables(extracted_dir)

            self._emit_progress(
                f"Created model: {pbi_model.name}",
                progress=82,
                phase="conversion",
                step_name="model_generation_complete",
                universe_name=universe.name,
            )

            # Phase 4: Generate TMDL output
            self._emit_progress(
                "Generating TMDL files",
                progress=85,
                phase="generation",
                step_name="tmdl_generation",
                universe_name=universe.name,
            )
            generated_files = self.tmdl_generator.generate(pbi_model, str(output_path))

            # Save raw joins as notes file for future relationship work
            joins_notes_path = None
            if universe.joins:
                joins_notes_path = output_path / "joins_notes.txt"
                _save_joins_notes(universe.joins, joins_notes_path)
                _append_generated_file(generated_files, joins_notes_path)

            report_paths, validation_summary = _generate_validation_reports(
                extracted_dir=extracted_dir,
                output_path=output_path,
                warnings=warnings,
            )
            for report_path in report_paths.values():
                _append_generated_file(generated_files, report_path)

            # Calculate duration before persisting final summary artifacts
            duration = time.time() - start_time
            summary_report_paths = dict(report_paths)
            summary_report_paths.update(
                {
                    "joins_notes": str(joins_notes_path) if joins_notes_path else "",
                    "migration_summary_json": str(output_path / "MIGRATION_SUMMARY.json"),
                    "migration_summary_md": str(output_path / "MIGRATION_SUMMARY.md"),
                    "output_root": str(output_path),
                    "extracted_dir": str(extracted_dir),
                    "model_dir": str(output_path / "pbit" / "Model"),
                }
            )
            summary_generated_files = list(generated_files)
            _append_generated_file(summary_generated_files, summary_report_paths["migration_summary_json"])
            _append_generated_file(summary_generated_files, summary_report_paths["migration_summary_md"])
            summary = _build_migration_summary(
                universe=universe,
                pbi_model=pbi_model,
                source_type=source_type,
                source_file=str(input_path) if isinstance(input_path, (str, Path)) else "stream",
                output_path=output_path,
                duration=duration,
                warnings=warnings,
                errors=[],
                generated_files=summary_generated_files,
                converted_calculations=converted_calculations,
                mapping_stats=mapping_stats,
                sync_stats=sync_stats,
                validations=validation_summary,
                report_paths=summary_report_paths,
            )
            summary_json_path, summary_md_path = extractor.save_migration_summary(summary)
            _append_generated_file(generated_files, summary_json_path)
            _append_generated_file(generated_files, summary_md_path)

            self._emit_progress(
                f"Generated {len(generated_files)} files",
                progress=100,
                phase="generation",
                step_name="generation_complete",
                universe_name=universe.name,
            )

            self._emit_completion(
                success=True,
                universe_name=universe.name,
                output_files=generated_files,
                tables_count=len(pbi_model.tables),
                measures_count=sum(len(t.measures) for t in pbi_model.tables),
                relationships_count=len(pbi_model.relationships),
            )

            return MigrationResult(
                success=True,
                output_path=str(output_path),
                source_file=str(input_path) if isinstance(input_path, (str, Path)) else "stream",
                model_name=pbi_model.name,
                tables_count=len(pbi_model.tables),
                columns_count=sum(len(t.columns) for t in pbi_model.tables),
                measures_count=sum(len(t.measures) for t in pbi_model.tables),
                relationships_count=len(pbi_model.relationships),
                warnings=warnings,
                errors=[],
                duration_seconds=duration,
                generated_files=generated_files,
            )

        except Exception as e:
            log_error(f"Migration failed: {e}")
            self._emit_progress(
                f"Migration failed: {e}",
                progress=100,
                phase="generation",
                step_name="migration_failed",
                message_type="error",
            )
            self._emit_error(str(e))
            errors.append(
                MigrationError(
                    code="MIGRATION_FAILED",
                    message=str(e),
                    source_object="migration",
                )
            )

            return MigrationResult(
                success=False,
                output_path=str(output_dir),
                source_file=str(input_path) if isinstance(input_path, (str, Path)) else "stream",
                errors=errors,
                warnings=warnings,
                duration_seconds=time.time() - start_time,
            )

    def migrate_crystal_report(
        self,
        rpt_path: Union[str, Path],
        rdl_path: Union[str, Path],
        output_dir: Union[str, Path],
        model_name: Optional[str] = None,
    ) -> MigrationResult:
        """Migrate a Crystal report using both the `.rpt` and `.rdl` inputs."""
        start_time = time.time()
        errors: list[MigrationError] = []
        warnings: list[MigrationWarning] = []

        try:
            self._emit_progress(
                "Starting Crystal Reports migration",
                progress=0,
                phase="parsing",
                step_name="initialization",
            )
            parser = CrystalReportParser(
                rpt_path=str(rpt_path),
                rdl_path=str(rdl_path),
                config=self.settings.to_dict(),
            )
            universe = parser.parse()

            for warning_text in parser.get_warnings():
                warnings.append(MigrationWarning(code="PARSER_WARNING", message=warning_text))
            for error_text in parser.get_errors():
                errors.append(
                    MigrationError(
                        code="PARSER_ERROR",
                        message=error_text,
                        source_object="crystal_parser",
                    )
                )

            warnings.append(
                MigrationWarning(
                    code="CRYSTAL_PARTIAL_SUPPORT",
                    message=(
                        "Crystal migration currently uses RPT metadata plus RDL datasets, "
                        "queries, and parameters. Crystal layout and formula extraction are partial."
                    ),
                    source_object=Path(rpt_path).name,
                )
            )

            self._emit_progress(
                f"Parsed Crystal report: {universe.name}",
                progress=25,
                phase="parsing",
                step_name="parse_complete",
                universe_name=universe.name,
            )

            self._emit_progress(
                "Analyzing universe structure",
                progress=25,
                phase="extraction",
                step_name="analyze_universe",
                universe_name=universe.name,
            )
            self._analyze_universe(universe)

            output_path = Path(output_dir)
            extracted_dir = output_path / "extracted"
            extracted_dir.mkdir(parents=True, exist_ok=True)

            extractor = MetadataExtractor(str(extracted_dir))
            extractor.save_source_file(Path(rpt_path))
            extractor.save_source_file(Path(rdl_path))

            self._emit_progress(
                "Saving extracted metadata",
                progress=31,
                phase="extraction",
                step_name="save_metadata",
                universe_name=universe.name,
            )
            extractor.save_universe_metadata(universe)
            extractor.save_tables_metadata(universe.tables, universe.objects, universe.connection)
            self._emit_progress(
                "Saved tables metadata",
                progress=37,
                phase="extraction",
                step_name="tables_saved",
                universe_name=universe.name,
            )
            extractor.save_objects_metadata(universe.objects)
            self._emit_progress(
                "Saved objects metadata",
                progress=43,
                phase="extraction",
                step_name="objects_saved",
                universe_name=universe.name,
            )
            extractor.save_filters_metadata(universe.filters)
            extractor.save_joins_metadata(universe.joins)
            if universe.connection:
                extractor.save_connection_metadata(universe.connection)

            extractor.save_config({
                "source_type": "crystal_reports",
                "rpt_file": str(rpt_path),
                "rdl_file": str(rdl_path),
                "model_name": model_name,
            })

            self._emit_progress(
                "Extraction complete",
                progress=50,
                phase="extraction",
                step_name="extraction_complete",
                universe_name=universe.name,
            )

            self._emit_progress(
                "Starting conversion",
                progress=50,
                phase="conversion",
                step_name="model_generation_start",
                universe_name=universe.name,
            )
            pbi_model = self.model_generator.generate(
                universe,
                model_name=model_name,
            )
            warnings.extend(self.model_generator.get_warnings())

            self._emit_progress(
                "Saving PBI model metadata",
                progress=78,
                phase="generation",
                step_name="save_pbi_metadata",
                universe_name=universe.name,
            )
            extractor.save_pbi_model_metadata(pbi_model)
            extractor.save_pbi_tables_metadata(pbi_model.tables)
            if pbi_model.relationships:
                extractor.save_pbi_relationships_metadata(pbi_model.relationships)

            converted_calculations = self.model_generator.get_converted_calculations()
            if not converted_calculations:
                converted_calculations = self._collect_converted_calculations(pbi_model)
            extractor.save_conversion_mapping(universe.objects, converted_calculations)
            mapping_stats = _load_calculation_mapping_stats(extracted_dir)
            self._emit_progress(
                "Syncing calculations to extracted tables",
                progress=81,
                phase="generation",
                step_name="sync_calculations",
                universe_name=universe.name,
            )
            sync_stats = CalculationSynchronizer().sync_calculations_to_tables(extracted_dir)

            self._emit_progress(
                f"Created model: {pbi_model.name}",
                progress=82,
                phase="conversion",
                step_name="model_generation_complete",
                universe_name=universe.name,
            )

            self._emit_progress(
                "Generating TMDL files",
                progress=85,
                phase="generation",
                step_name="tmdl_generation",
                universe_name=universe.name,
            )
            generated_files = self.tmdl_generator.generate(pbi_model, str(output_path))

            joins_notes_path = None
            if universe.joins:
                joins_notes_path = output_path / "joins_notes.txt"
                _save_joins_notes(universe.joins, joins_notes_path)
                _append_generated_file(generated_files, joins_notes_path)

            report_paths, validation_summary = _generate_validation_reports(
                extracted_dir=extracted_dir,
                output_path=output_path,
                warnings=warnings,
            )
            for report_path in report_paths.values():
                _append_generated_file(generated_files, report_path)

            duration = time.time() - start_time
            summary_report_paths = dict(report_paths)
            summary_report_paths.update(
                {
                    "joins_notes": str(joins_notes_path) if joins_notes_path else "",
                    "migration_summary_json": str(output_path / "MIGRATION_SUMMARY.json"),
                    "migration_summary_md": str(output_path / "MIGRATION_SUMMARY.md"),
                    "output_root": str(output_path),
                    "extracted_dir": str(extracted_dir),
                    "model_dir": str(output_path / "pbit" / "Model"),
                }
            )
            summary_generated_files = list(generated_files)
            _append_generated_file(
                summary_generated_files, summary_report_paths["migration_summary_json"]
            )
            _append_generated_file(
                summary_generated_files, summary_report_paths["migration_summary_md"]
            )
            summary = _build_migration_summary(
                universe=universe,
                pbi_model=pbi_model,
                source_type="crystal_reports",
                source_file=f"{rpt_path}, {rdl_path}",
                output_path=output_path,
                duration=duration,
                warnings=warnings,
                errors=[],
                generated_files=summary_generated_files,
                converted_calculations=converted_calculations,
                mapping_stats=mapping_stats,
                sync_stats=sync_stats,
                validations=validation_summary,
                report_paths=summary_report_paths,
            )
            summary_json_path, summary_md_path = extractor.save_migration_summary(summary)
            _append_generated_file(generated_files, summary_json_path)
            _append_generated_file(generated_files, summary_md_path)

            self._emit_progress(
                f"Generated {len(generated_files)} files",
                progress=100,
                phase="generation",
                step_name="generation_complete",
                universe_name=universe.name,
            )
            self._emit_completion(
                success=True,
                universe_name=universe.name,
                output_files=generated_files,
                tables_count=len(pbi_model.tables),
                measures_count=sum(len(t.measures) for t in pbi_model.tables),
                relationships_count=len(pbi_model.relationships),
            )

            return MigrationResult(
                success=True,
                output_path=str(output_path),
                source_file=f"Crystal Reports: {rpt_path}, {rdl_path}",
                model_name=pbi_model.name,
                tables_count=len(pbi_model.tables),
                columns_count=sum(len(t.columns) for t in pbi_model.tables),
                measures_count=sum(len(t.measures) for t in pbi_model.tables),
                relationships_count=len(pbi_model.relationships),
                warnings=warnings,
                errors=[],
                duration_seconds=duration,
                generated_files=generated_files,
            )

        except Exception as exc:
            log_error(f"Crystal report migration failed: {exc}")
            self._emit_progress(
                f"Crystal report migration failed: {exc}",
                progress=100,
                phase="generation",
                step_name="migration_failed",
                message_type="error",
            )
            self._emit_error(str(exc))
            errors.append(
                MigrationError(
                    code="MIGRATION_FAILED",
                    message=str(exc),
                    source_object="crystal_migration",
                )
            )
            return MigrationResult(
                success=False,
                output_path=str(output_dir),
                source_file=f"Crystal Reports: {rpt_path}, {rdl_path}",
                errors=errors,
                warnings=warnings,
                duration_seconds=time.time() - start_time,
            )

    def _parse_input(
        self,
        input_path: Union[str, Path, BinaryIO],
    ) -> BoUniverse:
        """
        Parse input file and return BoUniverse.

        Automatically detects file type and uses appropriate parser.
        """
        # Determine file type
        if isinstance(input_path, (str, Path)):
            path = Path(input_path)
            file_ext = path.suffix.lower()

            if file_ext == ".unx":
                parser = UnxParser(str(path))
            elif file_ext == ".unv":
                if UnvBinaryParser.is_binary_unv(str(path)):
                    log_info("Detected binary UNV format")
                    parser = UnvBinaryParser(str(path))
                else:
                    parser = UnvParser(str(path))
            elif file_ext in {".rpt", ".rdl"}:
                raise ValueError(
                    "Crystal migration requires both a .rpt and .rdl file. "
                    "Use migrate_crystal_report(rpt_path=..., rdl_path=...)."
                )
            else:
                # Try to detect from content
                parser = self._detect_parser(path)

            return parser.parse()

        else:
            # File-like object - try to detect type
            content = input_path.read()
            input_path.seek(0)

            if b"<blx:" in content or b"InformationDesign" in content:
                parser = UnxParser()
            elif CrystalReportParser._is_compound_document(content) or _is_rdl_content(content):
                raise ValueError(
                    "Crystal migration requires both a .rpt and .rdl file. "
                    "Use migrate_crystal_report(rpt_path=..., rdl_path=...)."
                )
            else:
                parser = UnvParser()

            return parser.parse_stream(input_path)

    def _detect_parser(self, path: Path) -> BaseUniverseParser:
        """Detect appropriate parser based on file content."""
        with open(path, 'rb') as f:
            header = f.read(1024)

        if path.suffix.lower() in {".rpt", ".rdl"} or CrystalReportParser._is_compound_document(header) or _is_rdl_content(header):
            raise ValueError(
                "Crystal migration requires both a .rpt and .rdl file. "
                "Use migrate_crystal_report(rpt_path=..., rdl_path=...)."
            )
        if b"<blx:" in header or b"InformationDesign" in header:
            return UnxParser(str(path))
        return UnvParser(str(path))

    def _save_joins_notes(self, joins, notes_path: Path) -> None:
        """Save raw join data as a notes file for future relationship work."""
        _save_joins_notes(joins, notes_path)

    def _collect_converted_calculations(self, model: PbiModel) -> list[dict]:
        """Collect converted measures and calculated columns for calculations.json."""
        return _collect_converted_calculations(model)

    def _analyze_universe(self, universe: BoUniverse) -> None:
        """
        Analyze universe structure and log statistics.
        """
        log_info(f"Universe: {universe.name}")
        log_info(f"  Tables: {len(universe.tables)}")
        log_info(f"  Joins: {len(universe.joins)}")
        log_info(f"  Objects: {len(universe.objects)}")
        log_info(f"  Hierarchies: {len(universe.hierarchies)}")
        log_info(f"  Filters: {len(universe.filters)}")

        # Count columns
        total_columns = sum(len(t.columns) for t in universe.tables)
        log_info(f"  Total columns: {total_columns}")

    def preview(
        self,
        input_path: Union[str, Path, BinaryIO],
    ) -> dict:
        """
        Generate a preview of the migration without full conversion.

        Args:
            input_path: Path to SAP BO universe file

        Returns:
            Preview dictionary with summary information
        """
        universe = self._parse_input(input_path)
        return self.model_generator.generate_preview(universe)


def _append_generated_file(generated_files: list[str], path: Union[str, Path]) -> None:
    """Append a generated artifact path if it is non-empty and not already listed."""
    path_str = str(path)
    if path_str and path_str not in generated_files:
        generated_files.append(path_str)


def _determine_single_file_source_type(input_path: Union[str, Path, BinaryIO]) -> str:
    """Map a single-file SAP BO input to its source type label."""
    return "universe"


def _is_rdl_content(content: bytes) -> bool:
    """Heuristic check for RDL content in a byte stream or file header."""
    text = content[:4096].decode("utf-8", errors="ignore").lower()
    return "<report" in text and "reportdefinition" in text


def _save_joins_notes(joins, notes_path: Path) -> None:
    """Save raw join data as a notes file for future relationship work."""
    lines = [
        "# SAP BO Universe Joins (Raw)",
        "#",
        "# These joins were extracted from SAP BO metadata and may still use SQL aliases",
        "# instead of fully resolved table names. They need alias resolution before they",
        "# can be converted to Power BI relationships.",
        "#",
        f"# Total joins: {len(joins)}",
        "",
    ]
    for join in joins:
        lines.append(f"{join.name}:")
        lines.append(f"  left:  {join.left_table}.{join.left_column}")
        lines.append(f"  right: {join.right_table}.{join.right_column}")
        lines.append(f"  cardinality: {join.cardinality}")
        lines.append("")
    notes_path.write_text("\n".join(lines), encoding="utf-8")
    log_info(f"Saved {len(joins)} joins to {notes_path}")


def _collect_converted_calculations(model: PbiModel) -> list[dict]:
    """Collect converted measures and calculated columns for calculations.json."""
    converted: list[dict] = []

    for table in model.tables:
        for column in table.columns:
            if not getattr(column, "is_calculated", False):
                continue
            converted.append(
                {
                    "table_name": table.name,
                    "bo_name": getattr(column, "bo_name", column.name),
                    "name": column.name,
                    "expression": getattr(column, "expression", None) or column.source_column or "",
                    "formula_type": "calculated_column",
                    "used_ai": False,
                }
            )
        for measure in table.measures:
            converted.append(
                {
                    "table_name": table.name,
                    "bo_name": measure.name,
                    "name": measure.name,
                    "expression": measure.expression,
                    "formula_type": "measure",
                    "used_ai": False,
                }
            )

    return converted


def _load_calculation_mapping_stats(extracted_dir: Path) -> dict[str, int]:
    """Load stable mapping counts from calculations.json for rerun-safe summaries."""
    calculations_path = extracted_dir / "calculations.json"
    if not calculations_path.exists():
        return {
            "mapped_tables_count": 0,
            "mapped_calculations_count": 0,
            "unmapped_calculations_count": 0,
        }

    calculations = json.loads(calculations_path.read_text(encoding="utf-8")).get("calculations", [])
    mapped = [calc for calc in calculations if calc.get("TableName")]
    return {
        "mapped_tables_count": len({calc.get("TableName") for calc in mapped}),
        "mapped_calculations_count": len(mapped),
        "unmapped_calculations_count": len(calculations) - len(mapped),
    }


def _generate_validation_reports(
    *,
    extracted_dir: Path,
    output_path: Path,
    warnings: list[MigrationWarning],
) -> tuple[dict[str, str], dict[str, Any]]:
    """Generate post-migration DAX and TMDL validation artifacts."""
    report_paths: dict[str, str] = {}
    validations: dict[str, Any] = {}

    dax_report_path = output_path / "DAX_VALIDATION_REPORT.md"
    try:
        dax_valid, dax_results, _ = validate_dax_references(extracted_dir, dax_report_path)
        validations["dax"] = {
            "status": "passed" if dax_valid else "issues_found",
            "checked": len(dax_results),
            "valid": sum(1 for result in dax_results if result.is_valid and not result.error),
            "invalid": sum(1 for result in dax_results if not result.is_valid and not result.error),
            "errors": sum(1 for result in dax_results if result.error),
            "report_path": str(dax_report_path),
        }
        report_paths["dax_validation_report"] = str(dax_report_path)
    except Exception as exc:
        message = f"DAX validation failed: {exc}"
        log_warning(message)
        warnings.append(
            MigrationWarning(
                code="DAX_VALIDATION_WARNING",
                message=message,
                source_object="validation",
            )
        )
        validations["dax"] = {
            "status": "error",
            "message": str(exc),
            "report_path": str(dax_report_path),
        }

    model_dir = output_path / "pbit" / "Model"
    tmdl_report_path = output_path / "TMDL_VALIDATION_REPORT.md"
    try:
        tmdl_result = validate_tmdl_directory(model_dir)
        generate_tmdl_validation_report(tmdl_result, tmdl_report_path)
        validations["tmdl"] = {
            "status": "passed" if tmdl_result.is_valid else "issues_found",
            "files_checked": tmdl_result.files_checked,
            "tables_found": len(tmdl_result.tables_found),
            "measures_found": len(tmdl_result.measures_found),
            "relationships_found": tmdl_result.relationships_found,
            "errors": sum(1 for issue in tmdl_result.issues if issue.severity == "error"),
            "warnings": sum(1 for issue in tmdl_result.issues if issue.severity == "warning"),
            "report_path": str(tmdl_report_path),
        }
        report_paths["tmdl_validation_report"] = str(tmdl_report_path)
    except Exception as exc:
        message = f"TMDL validation failed: {exc}"
        log_warning(message)
        warnings.append(
            MigrationWarning(
                code="TMDL_VALIDATION_WARNING",
                message=message,
                source_object="validation",
            )
        )
        validations["tmdl"] = {
            "status": "error",
            "message": str(exc),
            "report_path": str(tmdl_report_path),
        }

    return report_paths, validations


def _build_migration_summary(
    *,
    universe: BoUniverse,
    pbi_model: PbiModel,
    source_type: str,
    source_file: str,
    output_path: Path,
    duration: float,
    warnings: list[MigrationWarning],
    errors: list[MigrationError],
    generated_files: list[str],
    converted_calculations: list[dict[str, Any]],
    mapping_stats: dict[str, int],
    sync_stats: dict[str, int],
    validations: dict[str, Any],
    report_paths: dict[str, str],
) -> dict[str, Any]:
    """Build the migration summary payload persisted as JSON and Markdown."""
    report_paths = {key: value for key, value in report_paths.items() if value}

    return {
        "generated_at": datetime.now().isoformat(),
        "migration": {
            "success": True,
            "universe_name": universe.name,
            "source_file": source_file,
            "source_type": source_type,
            "output_dir": str(output_path),
            "duration_seconds": round(duration, 3),
        },
        "source": {
            "tables": len(universe.tables),
            "columns": sum(len(table.columns) for table in universe.tables),
            "objects": len(universe.objects),
            "joins": len(universe.joins),
            "actual_calculations": sum(
                1 for obj in universe.objects if is_actual_calculation(obj.expression)
            ),
        },
        "relationships": {
            "raw_joins": len(universe.joins),
            "power_bi_relationships": len(pbi_model.relationships),
            "joins_notes_available": "joins_notes" in report_paths,
        },
        "output": {
            "tables": len(pbi_model.tables),
            "columns": sum(len(table.columns) for table in pbi_model.tables),
            "measures": sum(len(table.measures) for table in pbi_model.tables),
            "relationships": len(pbi_model.relationships),
            "generated_files_count": len(generated_files),
            "synced_tables_count": mapping_stats.get("mapped_tables_count", len(sync_stats)),
            "synced_calculations_count": mapping_stats.get("mapped_calculations_count", sum(sync_stats.values())),
            "unmapped_calculations_count": mapping_stats.get("unmapped_calculations_count", 0),
        },
        "calculations": {
            "converted_total": len(converted_calculations),
            "converted_measures": sum(
                1 for calc in converted_calculations if calc.get("formula_type") == "measure"
            ),
            "converted_columns": sum(
                1 for calc in converted_calculations if calc.get("formula_type") == "calculated_column"
            ),
            "ai_converted": sum(1 for calc in converted_calculations if calc.get("used_ai")),
            "rule_based_converted": sum(
                1 for calc in converted_calculations if not calc.get("used_ai")
            ),
            "depends_on_measures": sum(
                1 for calc in converted_calculations if calc.get("depends_on_measures")
            ),
        },
        "validations": validations,
        "issues": {
            "warnings_count": len(warnings),
            "errors_count": len(errors),
            "warnings": [asdict(warning) for warning in warnings],
            "errors": [asdict(error) for error in errors],
        },
        "report_paths": report_paths,
    }


def _normalize_settings(
    settings: Optional[Union[Settings, dict]],
    task_id: Optional[str] = None,
) -> Settings:
    """
    Normalize settings to a Settings object.

    Args:
        settings: Settings object or dict
        task_id: Optional task ID to set as job_id

    Returns:
        Settings object with job_id set if provided
    """
    if settings is None:
        normalized = load_settings()
    elif isinstance(settings, dict):
        normalized = load_settings(overrides=settings)
    else:
        normalized = settings

    # Set job_id from task_id if provided
    if task_id:
        normalized.job_id = task_id

    return normalized


def migrate_single_universe(
    input_path: Union[str, Path],
    output_dir: Union[str, Path],
    model_name: Optional[str] = None,
    settings: Optional[Union[Settings, dict]] = None,
    progress_callback: Optional[Callable[[str, int, str], None]] = None,
    task_id: Optional[str] = None,
) -> MigrationResult:
    """
    Convenience function to migrate a single SAP BO universe file.

    This is the primary entry point for most migrations.

    Args:
        input_path: Path to SAP BO universe file (.unx or .unv)
        output_dir: Output directory for TMDL files
        model_name: Optional name for the Power BI model
        settings: Optional configuration settings (Settings object or dict)
        progress_callback: Optional callback for progress updates
        task_id: Optional task ID for logging/tracking

    Returns:
        MigrationResult with status and details

    Example:
        result = migrate_single_universe(
            input_path="Sales.unx",
            output_dir="./output",
            model_name="Sales_Model",
            task_id="abc-123"
        )

        if result.success:
            print(f"Migration complete!")
            print(f"Tables: {result.tables_count}")
            print(f"Measures: {result.measures_count}")
        else:
            for error in result.errors:
                print(f"Error: {error.message}")
    """
    normalized_settings = _normalize_settings(settings, task_id)

    migrator = SapBoMigrator(
        settings=normalized_settings,
        progress_callback=progress_callback,
    )

    return migrator.migrate(
        input_path=input_path,
        output_dir=output_dir,
        model_name=model_name,
    )


def migrate_crystal_report(
    rpt_path: Union[str, Path],
    rdl_path: Union[str, Path],
    output_dir: Union[str, Path],
    model_name: Optional[str] = None,
    settings: Optional[Union[Settings, dict]] = None,
    progress_callback: Optional[Callable[[str, int, str], None]] = None,
    task_id: Optional[str] = None,
) -> MigrationResult:
    """
    Convenience function to migrate a Crystal report using both `.rpt` and `.rdl`.

    Crystal migration is a paired-input flow similar to IDT projects. The `.rpt`
    provides Crystal report metadata while the `.rdl` provides datasets, queries,
    parameters, and paginated-report structure.
    """
    normalized_settings = _normalize_settings(settings, task_id)

    migrator = SapBoMigrator(
        settings=normalized_settings,
        progress_callback=progress_callback,
    )

    return migrator.migrate_crystal_report(
        rpt_path=rpt_path,
        rdl_path=rdl_path,
        output_dir=output_dir,
        model_name=model_name,
    )


def migrate_idt_project(
    blx_path: Union[str, Path],
    dfx_path: Union[str, Path],
    output_dir: Union[str, Path],
    model_name: Optional[str] = None,
    settings: Optional[Union[Settings, dict]] = None,
    progress_callback: Optional[Callable[[str, int, str], None]] = None,
    task_id: Optional[str] = None,
) -> MigrationResult:
    """
    Migrate an IDT project (BLX + DFX files) to Power BI TMDL.

    IDT (Information Design Tool) projects consist of two files:
    - BLX (Business Layer): Contains dimensions, measures, and semantic objects
    - DFX (Data Foundation): Contains tables, joins, and physical layer

    Args:
        blx_path: Path to Business Layer file (.blx)
        dfx_path: Path to Data Foundation file (.dfx)
        output_dir: Output directory for TMDL files
        model_name: Optional name for the Power BI model
        settings: Optional configuration settings (Settings object or dict)
        progress_callback: Optional callback for progress updates
        task_id: Optional task ID for logging/tracking

    Returns:
        MigrationResult with status and details

    Example:
        result = migrate_idt_project(
            blx_path="Sales.blx",
            dfx_path="Sales.dfx",
            output_dir="./output",
            model_name="Sales_Model",
            task_id="abc-123"
        )

        if result.success:
            print(f"Migration complete!")
            print(f"Tables: {result.tables_count}")
            print(f"Measures: {result.measures_count}")
        else:
            for error in result.errors:
                print(f"Error: {error.message}")
    """
    start_time = time.time()
    errors: list[MigrationError] = []
    warnings: list[MigrationWarning] = []

    # Initialize and normalize settings
    settings = _normalize_settings(settings, task_id)
    if settings.job_id:
        set_websocket_task_info(settings.job_id, total_steps=13)

    def emit_progress(
        message: str,
        *,
        progress: int,
        phase: str,
        step_name: str,
        universe_name: Optional[str] = None,
        message_type: str = "info",
        options: Optional[dict] = None,
    ) -> None:
        logging_helper(
            message,
            progress=progress,
            message_type=message_type,
            universe_name=universe_name,
            step_name=step_name,
            phase=phase,
            options=options,
        )
        if progress_callback:
            try:
                progress_callback(phase, progress, message)
            except Exception as exc:
                log_warning(f"Progress callback failed: {exc}")

    try:
        # Phase 1: Parse IDT project files
        emit_progress(
            "Starting IDT project migration",
            progress=0,
            phase="parsing",
            step_name="initialization",
        )
        log_info(f"Parsing IDT project: BLX={blx_path}, DFX={dfx_path}")

        parser = IdtProjectParser(
            blx_path=str(blx_path),
            dfx_path=str(dfx_path),
            config=settings.to_dict(),
        )
        universe = parser.parse()

        # Collect parser warnings/errors
        for w in parser.get_warnings():
            warnings.append(MigrationWarning(code="PARSER_WARNING", message=w))
        for e in parser.get_errors():
            errors.append(MigrationError(code="PARSER_ERROR", message=e, source_object="parser"))

        emit_progress(
            f"Parsed IDT project: {universe.name}",
            progress=25,
            phase="parsing",
            step_name="parse_complete",
            universe_name=universe.name,
        )

        # Phase 2: Extract and analyze
        emit_progress(
            "Analyzing universe structure",
            progress=25,
            phase="extraction",
            step_name="analyze_universe",
            universe_name=universe.name,
        )
        log_info(f"Universe: {universe.name}")
        log_info(f"  Tables: {len(universe.tables)}")
        log_info(f"  Joins: {len(universe.joins)}")
        log_info(f"  Objects: {len(universe.objects)}")

        # Initialize metadata extractor and save extracted content
        output_path = Path(output_dir)
        extracted_dir = output_path / "extracted"
        extracted_dir.mkdir(parents=True, exist_ok=True)

        extractor = MetadataExtractor(str(extracted_dir))

        # Copy source files to extracted folder
        extractor.save_source_file(Path(blx_path))
        extractor.save_source_file(Path(dfx_path))

        # Save extracted metadata to JSON files
        emit_progress(
            "Saving extracted metadata",
            progress=31,
            phase="extraction",
            step_name="save_metadata",
            universe_name=universe.name,
        )
        extractor.save_universe_metadata(universe)
        extractor.save_tables_metadata(universe.tables, universe.objects, universe.connection)
        emit_progress(
            "Saved tables metadata",
            progress=37,
            phase="extraction",
            step_name="tables_saved",
            universe_name=universe.name,
        )
        extractor.save_objects_metadata(universe.objects)
        emit_progress(
            "Saved objects metadata",
            progress=43,
            phase="extraction",
            step_name="objects_saved",
            universe_name=universe.name,
        )
        extractor.save_joins_metadata(universe.joins)
        if universe.connection:
            extractor.save_connection_metadata(universe.connection)

        # Save config
        extractor.save_config({
            "source_type": "idt_project",
            "blx_file": str(blx_path),
            "dfx_file": str(dfx_path),
            "model_name": model_name,
        })

        emit_progress(
            "Extraction complete",
            progress=50,
            phase="extraction",
            step_name="extraction_complete",
            universe_name=universe.name,
        )

        # Initialize components for conversion
        config_dict = settings.to_dict()
        converter_config = config_dict.get("converter", {})

        # Initialize DAX API client if enabled
        dax_api_client = None
        if settings.converter.use_dax_api:
            log_info("Initializing DAX API client for AI-powered conversion")
            api_config = DaxApiConfig(
                base_url=settings.converter.dax_api_url,
                timeout=settings.converter.dax_api_timeout,
                use_rag=settings.converter.use_rag,
            )
            dax_api_client = DaxApiClient(api_config)
            if dax_api_client.check_availability():
                log_info("DAX API available - using AI-powered conversion")
            else:
                log_warning("DAX API not available - falling back to rule-based conversion")
                dax_api_client = None

        # Model generator
        model_generator = ModelGenerator(
            llm_client=None,
            config=config_dict,
            dax_api_client=dax_api_client,
        )

        # TMDL generator
        tmdl_generator = TmdlGenerator(
            output_encoding=settings.output.output_encoding,
        )

        # Phase 3: Convert to Power BI model
        emit_progress(
            "Starting conversion",
            progress=50,
            phase="conversion",
            step_name="model_generation_start",
            universe_name=universe.name,
        )
        pbi_model = model_generator.generate(
            universe,
            model_name=model_name,
        )
        warnings.extend(model_generator.get_warnings())

        # Save PBI model metadata to extracted folder
        emit_progress(
            "Saving PBI model metadata",
            progress=78,
            phase="generation",
            step_name="save_pbi_metadata",
            universe_name=universe.name,
        )
        extractor.save_pbi_model_metadata(pbi_model)
        extractor.save_pbi_tables_metadata(pbi_model.tables)
        if pbi_model.relationships:
            extractor.save_pbi_relationships_metadata(pbi_model.relationships)

        converted_calculations = model_generator.get_converted_calculations()
        if not converted_calculations:
            converted_calculations = _collect_converted_calculations(pbi_model)
        extractor.save_conversion_mapping(universe.objects, converted_calculations)
        mapping_stats = _load_calculation_mapping_stats(extracted_dir)
        emit_progress(
            "Syncing calculations to extracted tables",
            progress=81,
            phase="generation",
            step_name="sync_calculations",
            universe_name=universe.name,
        )
        sync_stats = CalculationSynchronizer().sync_calculations_to_tables(extracted_dir)

        emit_progress(
            f"Created model: {pbi_model.name}",
            progress=82,
            phase="conversion",
            step_name="model_generation_complete",
            universe_name=universe.name,
        )

        # Phase 4: Generate TMDL output
        emit_progress(
            "Generating TMDL files",
            progress=85,
            phase="generation",
            step_name="tmdl_generation",
            universe_name=universe.name,
        )
        generated_files = tmdl_generator.generate(pbi_model, str(output_path))

        joins_notes_path = None
        if universe.joins:
            joins_notes_path = output_path / "joins_notes.txt"
            _save_joins_notes(universe.joins, joins_notes_path)
            _append_generated_file(generated_files, joins_notes_path)

        report_paths, validation_summary = _generate_validation_reports(
            extracted_dir=extracted_dir,
            output_path=output_path,
            warnings=warnings,
        )
        for report_path in report_paths.values():
            _append_generated_file(generated_files, report_path)

        duration = time.time() - start_time
        summary_report_paths = dict(report_paths)
        summary_report_paths.update(
            {
                "joins_notes": str(joins_notes_path) if joins_notes_path else "",
                "migration_summary_json": str(output_path / "MIGRATION_SUMMARY.json"),
                "migration_summary_md": str(output_path / "MIGRATION_SUMMARY.md"),
                "output_root": str(output_path),
                "extracted_dir": str(extracted_dir),
                "model_dir": str(output_path / "pbit" / "Model"),
            }
        )
        summary_generated_files = list(generated_files)
        _append_generated_file(summary_generated_files, summary_report_paths["migration_summary_json"])
        _append_generated_file(summary_generated_files, summary_report_paths["migration_summary_md"])
        summary = _build_migration_summary(
            universe=universe,
            pbi_model=pbi_model,
            source_type="idt_project",
            source_file=f"{blx_path}, {dfx_path}",
            output_path=output_path,
            duration=duration,
            warnings=warnings,
            errors=[],
            generated_files=summary_generated_files,
            converted_calculations=converted_calculations,
            mapping_stats=mapping_stats,
            sync_stats=sync_stats,
            validations=validation_summary,
            report_paths=summary_report_paths,
        )
        summary_json_path, summary_md_path = extractor.save_migration_summary(summary)
        _append_generated_file(generated_files, summary_json_path)
        _append_generated_file(generated_files, summary_md_path)

        emit_progress(
            f"Generated {len(generated_files)} files",
            progress=100,
            phase="generation",
            step_name="generation_complete",
            universe_name=universe.name,
        )

        if settings.job_id:
            send_sap_bo_completion(
                task_id=settings.job_id,
                success=True,
                universe_name=universe.name,
                output_files=generated_files,
                tables_count=len(pbi_model.tables),
                measures_count=sum(len(t.measures) for t in pbi_model.tables),
                relationships_count=len(pbi_model.relationships),
            )

        return MigrationResult(
            success=True,
            output_path=str(output_path),
            source_file=f"IDT Project: {blx_path}, {dfx_path}",
            model_name=pbi_model.name,
            tables_count=len(pbi_model.tables),
            columns_count=sum(len(t.columns) for t in pbi_model.tables),
            measures_count=sum(len(t.measures) for t in pbi_model.tables),
            relationships_count=len(pbi_model.relationships),
            warnings=warnings,
            errors=[],
            duration_seconds=duration,
            generated_files=generated_files,
        )

    except Exception as e:
        log_error(f"IDT project migration failed: {e}")
        emit_progress(
            f"IDT project migration failed: {e}",
            progress=100,
            phase="generation",
            step_name="migration_failed",
            message_type="error",
        )
        if settings.job_id:
            send_sap_bo_error(
                task_id=settings.job_id,
                error_message=str(e),
                error_type="MIGRATION_FAILED",
            )
        errors.append(
            MigrationError(
                code="MIGRATION_FAILED",
                message=str(e),
                source_object="idt_migration",
            )
        )

        return MigrationResult(
            success=False,
            output_path=str(output_dir),
            source_file=f"IDT Project: {blx_path}, {dfx_path}",
            errors=errors,
            warnings=warnings,
            duration_seconds=time.time() - start_time,
        )


# CLI support
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Migrate SAP BusinessObjects single-file sources to Power BI artifacts"
    )
    parser.add_argument(
        "input_file",
        help="Path to SAP BO input file (.unx or .unv)"
    )
    parser.add_argument(
        "-o", "--output",
        default="./output",
        help="Output directory for TMDL files"
    )
    parser.add_argument(
        "-n", "--name",
        help="Name for the Power BI model"
    )
    parser.add_argument(
        "-c", "--config",
        help="Path to configuration YAML file"
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Enable verbose output"
    )

    args = parser.parse_args()

    # Load settings
    settings = load_settings(yaml_path=args.config)
    settings.verbose = args.verbose

    # Progress callback for CLI
    def cli_progress(phase: str, percent: int, message: str):
        if args.verbose or percent in (0, 25, 50, 75, 100):
            print(f"[{percent:3d}%] {phase}: {message}")

    # Run migration
    result = migrate_single_universe(
        input_path=args.input_file,
        output_dir=args.output,
        model_name=args.name,
        settings=settings,
        progress_callback=cli_progress,
    )

    # Report results
    if result.success:
        print(f"\nMigration successful!")
        print(f"  Output: {result.output_path}")
        print(f"  Model: {result.model_name}")
        print(f"  Tables: {result.tables_count}")
        print(f"  Measures: {result.measures_count}")
        print(f"  Relationships: {result.relationships_count}")
        print(f"  Duration: {result.duration_seconds:.2f}s")

        if result.warnings:
            print(f"\nWarnings ({len(result.warnings)}):")
            for w in result.warnings[:5]:
                print(f"  - {w.message}")
            if len(result.warnings) > 5:
                print(f"  ... and {len(result.warnings) - 5} more")
    else:
        print(f"\nMigration failed!")
        for error in result.errors:
            print(f"  Error: {error.message}")
        exit(1)
