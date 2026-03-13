#!/usr/bin/env python3
"""
SAP BO Migrator Test Runner

Easy test execution with different test types.

Usage:
    python run_tests.py                    # Run all tests
    python run_tests.py migration          # Run migration tests only
    python run_tests.py validation         # Run validation tests only
    python run_tests.py api                # Run API tests only
    python run_tests.py --compile          # Run with PBIT compilation
"""

import sys
import subprocess
from pathlib import Path


def print_usage():
    """Print usage information."""
    print(__doc__)
    print("Test types:")
    print("  migration   - Test SAP BO universe migration")
    print("  validation  - Test DAX and relationship validation")
    print("  api         - Test public API functions")
    print("  all         - Run all tests (default)")
    print("")
    print("Options:")
    print("  --compile   - Include online PBIT compilation")
    print("  --verbose   - Verbose output")
    print("  --help      - Show this help")


def run_tests(test_type: str = "all", with_compile: bool = False, verbose: bool = False):
    """Run the specified test type."""
    tests_dir = Path(__file__).parent / "tests"

    args = [sys.executable]

    if test_type in ("migration", "all"):
        script = tests_dir / "test_sap_bo_migration.py"
        if script.exists():
            cmd = args + [str(script)]
            if with_compile:
                cmd.append("--compile")
            if verbose:
                cmd.append("--verbose")
            print(f"\n{'='*60}")
            print(f"Running: {' '.join(cmd)}")
            print(f"{'='*60}\n")
            subprocess.run(cmd)

    if test_type in ("validation", "all"):
        script = tests_dir / "test_validation.py"
        if script.exists():
            cmd = args + [str(script)]
            if verbose:
                cmd.append("--verbose")
            print(f"\n{'='*60}")
            print(f"Running: {' '.join(cmd)}")
            print(f"{'='*60}\n")
            subprocess.run(cmd)

    if test_type in ("api", "all"):
        script = tests_dir / "test_api.py"
        if script.exists():
            cmd = args + [str(script)]
            if verbose:
                cmd.append("--verbose")
            print(f"\n{'='*60}")
            print(f"Running: {' '.join(cmd)}")
            print(f"{'='*60}\n")
            subprocess.run(cmd)


def main():
    """Main entry point."""
    if "--help" in sys.argv or "-h" in sys.argv:
        print_usage()
        return

    test_type = "all"
    with_compile = "--compile" in sys.argv
    verbose = "--verbose" in sys.argv or "-v" in sys.argv

    # Get test type from args
    for arg in sys.argv[1:]:
        if not arg.startswith("-"):
            test_type = arg
            break

    if test_type not in ("migration", "validation", "api", "all"):
        print(f"Unknown test type: {test_type}")
        print_usage()
        sys.exit(1)

    print(f"SAP BO Migrator Test Runner")
    print(f"Test type: {test_type}")
    print(f"With compile: {with_compile}")
    print(f"Verbose: {verbose}")

    run_tests(test_type, with_compile, verbose)


if __name__ == "__main__":
    main()
