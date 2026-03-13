#!/usr/bin/env python3
"""
Run Migration and Online Compile

Orchestrates SAP BO migration followed by online PBIT compilation.
Similar to Tableau migrator's run_tableau_migration_and_online_compile.py.

Usage:
    python scripts/run_migration_and_compile.py
    python scripts/run_migration_and_compile.py --universe path/to/universe.unx
    python scripts/run_migration_and_compile.py --input-dir ./input --output-dir ./output
"""

import argparse
import sys
import time
from pathlib import Path

# Add parent to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from sap_bo_migrator import migrate_single_universe
from scripts.compile.compile_pbit_online import PbitCompiler


def run_migration_and_compile(
    input_path: Path,
    output_dir: Path,
    endpoint: str = "https://pbi-tools-for-agents-production.up.railway.app",
    verbose: bool = False,
) -> dict:
    """
    Run migration on a universe file and compile to PBIT.

    Args:
        input_path: Path to .unx or .unv file
        output_dir: Output directory
        endpoint: PBIT compile service endpoint
        verbose: Enable verbose output

    Returns:
        Dict with results
    """
    results = {
        'input': str(input_path),
        'migration_success': False,
        'compile_success': False,
        'pbit_path': None,
        'errors': [],
    }

    # Progress callback
    def progress(phase, percent, message):
        if verbose:
            print(f"  [{percent:3d}%] {phase}: {message}")

    # Step 1: Run migration
    print(f"\n{'='*60}")
    print(f"Step 1: Migrating {input_path.name}")
    print(f"{'='*60}")

    project_dir = output_dir / input_path.stem
    project_dir.mkdir(parents=True, exist_ok=True)

    start_time = time.time()
    result = migrate_single_universe(
        input_path=str(input_path),
        output_dir=str(project_dir),
        progress_callback=progress,
    )
    migration_duration = time.time() - start_time

    results['migration_success'] = result.success
    results['migration_duration'] = migration_duration
    results['tables_count'] = result.tables_count or 0
    results['measures_count'] = result.measures_count or 0
    results['relationships_count'] = result.relationships_count or 0

    if not result.success:
        print(f"\nMigration FAILED")
        for error in result.errors or []:
            print(f"  Error: {error.message}")
            results['errors'].append(error.message)
        return results

    print(f"\nMigration SUCCESS ({migration_duration:.2f}s)")
    print(f"  Tables: {result.tables_count}")
    print(f"  Measures: {result.measures_count}")
    print(f"  Relationships: {result.relationships_count}")

    # Step 2: Compile PBIT
    print(f"\n{'='*60}")
    print(f"Step 2: Compiling PBIT")
    print(f"{'='*60}")

    compiler = PbitCompiler(endpoint=endpoint)

    # Check service health
    print("Checking compile service...")
    health = compiler.health_check()
    if health.get('status') != 'ok':
        print(f"  Service not available: {health}")
        results['errors'].append("Compile service not available")
        return results

    print("  Service is healthy")

    # Compile
    start_time = time.time()
    compile_result = compiler.compile(
        project_dir=project_dir,
        output_name=input_path.stem,
    )
    compile_duration = time.time() - start_time

    results['compile_success'] = compile_result.get('success', False)
    results['compile_duration'] = compile_duration

    if compile_result.get('success'):
        results['pbit_path'] = compile_result.get('pbit_path')
        print(f"\nCompile SUCCESS ({compile_duration:.2f}s)")
        print(f"  PBIT: {results['pbit_path']}")
    else:
        print(f"\nCompile FAILED")
        print(f"  Error: {compile_result.get('error')}")
        results['errors'].append(compile_result.get('error', 'Unknown compile error'))

    return results


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(description="Run SAP BO Migration and Compile")
    parser.add_argument("--universe", "-u", help="Single universe file to process")
    parser.add_argument("--input-dir", "-i", default="./input", help="Input directory")
    parser.add_argument("--output-dir", "-o", default="./test_output", help="Output directory")
    parser.add_argument("--endpoint", default="https://pbi-tools-for-agents-production.up.railway.app")
    parser.add_argument("--verbose", "-v", action="store_true")

    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    all_results = []

    if args.universe:
        # Single file
        input_path = Path(args.universe)
        if not input_path.exists():
            print(f"Error: File not found: {input_path}")
            sys.exit(1)

        result = run_migration_and_compile(
            input_path=input_path,
            output_dir=output_dir,
            endpoint=args.endpoint,
            verbose=args.verbose,
        )
        all_results.append(result)

    else:
        # Process all files in input directory
        input_dir = Path(args.input_dir)
        if not input_dir.exists():
            print(f"Error: Input directory not found: {input_dir}")
            sys.exit(1)

        files = []
        for ext in ["*.unx", "*.unv"]:
            files.extend(input_dir.glob(ext))
            files.extend(input_dir.glob(f"**/{ext}"))

        if not files:
            print(f"No universe files found in: {input_dir}")
            sys.exit(1)

        print(f"Found {len(files)} universe file(s)")

        for file in sorted(set(files)):
            result = run_migration_and_compile(
                input_path=file,
                output_dir=output_dir,
                endpoint=args.endpoint,
                verbose=args.verbose,
            )
            all_results.append(result)

    # Summary
    print(f"\n{'='*60}")
    print("SUMMARY")
    print(f"{'='*60}")

    total = len(all_results)
    migration_success = sum(1 for r in all_results if r['migration_success'])
    compile_success = sum(1 for r in all_results if r['compile_success'])

    print(f"Total processed: {total}")
    print(f"Migration success: {migration_success}/{total}")
    print(f"Compile success: {compile_success}/{migration_success}")

    if any(not r['migration_success'] or not r['compile_success'] for r in all_results):
        sys.exit(1)


if __name__ == "__main__":
    main()
