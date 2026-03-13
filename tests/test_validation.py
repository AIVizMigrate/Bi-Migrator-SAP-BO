#!/usr/bin/env python3
"""
Validation Test Suite for SAP BO Migrator

Tests DAX validation, relationship validation, and TMDL structure validation.

Usage:
    python tests/test_validation.py
    python tests/test_validation.py --project ./test_output/MyProject
    python tests/test_validation.py --verbose
"""

import argparse
import json
import sys
from pathlib import Path

# Add parent to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from sap_bo_migrator.validators import (
    DaxValidator,
    validate_dax_expression,
    RelationshipValidator,
    validate_relationships,
    TmdlValidator,
    validate_tmdl_structure,
)


class ValidationTestSuite:
    """Test suite for all validators."""

    def __init__(self, verbose: bool = False):
        self.verbose = verbose
        self.results = {
            'dax': [],
            'relationships': [],
            'tmdl': [],
        }

    def run_all_tests(self) -> bool:
        """Run all validation tests."""
        print("\n" + "=" * 60)
        print("SAP BO Migrator Validation Test Suite")
        print("=" * 60)

        all_passed = True

        # DAX validation tests
        print("\n[1/3] Testing DAX Validator...")
        dax_passed = self.test_dax_validator()
        all_passed = all_passed and dax_passed
        print(f"      {'PASSED' if dax_passed else 'FAILED'}")

        # Relationship validation tests
        print("\n[2/3] Testing Relationship Validator...")
        rel_passed = self.test_relationship_validator()
        all_passed = all_passed and rel_passed
        print(f"      {'PASSED' if rel_passed else 'FAILED'}")

        # TMDL structure tests
        print("\n[3/3] Testing TMDL Validator...")
        tmdl_passed = self.test_tmdl_validator()
        all_passed = all_passed and tmdl_passed
        print(f"      {'PASSED' if tmdl_passed else 'FAILED'}")

        print("\n" + "=" * 60)
        print(f"Overall: {'ALL TESTS PASSED' if all_passed else 'SOME TESTS FAILED'}")
        print("=" * 60)

        return all_passed

    def test_dax_validator(self) -> bool:
        """Test DAX validator functionality."""
        test_cases = [
            # Valid expressions
            ("SUM(Sales[Amount])", True, "Basic SUM"),
            ("CALCULATE(SUM(Sales[Amount]), Product[Category] = \"Electronics\")", True, "CALCULATE with filter"),
            ("[Total Sales] + [Total Cost]", True, "Measure references"),
            ("IF(ISBLANK(Sales[Quantity]), 0, Sales[Quantity])", True, "IF with ISBLANK"),

            # Invalid expressions
            ("SUM(Sales[Amount]", False, "Missing closing paren"),
            ("Sales[Amount", False, "Missing closing bracket"),
            ("\"unclosed string", False, "Unclosed string"),

            # Edge cases
            ("", True, "Empty expression"),
            ("   ", True, "Whitespace only"),
            ("DIVIDE(Sales[Revenue], Sales[Units], 0)", True, "DIVIDE function"),
        ]

        passed = 0
        failed = 0

        for expression, expected_valid, description in test_cases:
            is_valid, issues = validate_dax_expression(expression)
            test_passed = is_valid == expected_valid

            if test_passed:
                passed += 1
                if self.verbose:
                    print(f"      PASS: {description}")
            else:
                failed += 1
                print(f"      FAIL: {description}")
                print(f"            Expected valid={expected_valid}, got valid={is_valid}")
                if issues:
                    for issue in issues:
                        print(f"            Issue: {issue.message}")

            self.results['dax'].append({
                'expression': expression,
                'description': description,
                'expected': expected_valid,
                'actual': is_valid,
                'passed': test_passed,
            })

        print(f"      Results: {passed} passed, {failed} failed")
        return failed == 0

    def test_relationship_validator(self) -> bool:
        """Test relationship validator functionality."""
        # Set up test tables
        tables = {
            'Sales': {'OrderID', 'ProductID', 'CustomerID', 'Amount', 'Date'},
            'Products': {'ProductID', 'ProductName', 'Category', 'Price'},
            'Customers': {'CustomerID', 'CustomerName', 'Region'},
        }

        test_relationships = [
            # Valid relationships
            {
                'name': 'Sales_Products',
                'from_table': 'Sales',
                'from_column': 'ProductID',
                'to_table': 'Products',
                'to_column': 'ProductID',
                'expected_valid': True,
            },
            {
                'name': 'Sales_Customers',
                'from_table': 'Sales',
                'from_column': 'CustomerID',
                'to_table': 'Customers',
                'to_column': 'CustomerID',
                'expected_valid': True,
            },
            # Invalid - unknown table
            {
                'name': 'Sales_Orders',
                'from_table': 'Sales',
                'from_column': 'OrderID',
                'to_table': 'Orders',
                'to_column': 'OrderID',
                'expected_valid': False,
            },
            # Invalid - unknown column
            {
                'name': 'Sales_Products_Invalid',
                'from_table': 'Sales',
                'from_column': 'InvalidColumn',
                'to_table': 'Products',
                'to_column': 'ProductID',
                'expected_valid': False,
            },
        ]

        validator = RelationshipValidator(tables=tables)
        passed = 0
        failed = 0

        for rel in test_relationships:
            issues = validator.validate_relationship(
                name=rel['name'],
                from_table=rel['from_table'],
                from_column=rel['from_column'],
                to_table=rel['to_table'],
                to_column=rel['to_column'],
            )

            has_errors = any(i.severity == 'error' for i in issues)
            is_valid = not has_errors
            test_passed = is_valid == rel['expected_valid']

            if test_passed:
                passed += 1
                if self.verbose:
                    print(f"      PASS: {rel['name']}")
            else:
                failed += 1
                print(f"      FAIL: {rel['name']}")
                print(f"            Expected valid={rel['expected_valid']}, got valid={is_valid}")
                for issue in issues:
                    print(f"            Issue: {issue.message}")

            self.results['relationships'].append({
                'name': rel['name'],
                'expected': rel['expected_valid'],
                'actual': is_valid,
                'passed': test_passed,
            })

        print(f"      Results: {passed} passed, {failed} failed")
        return failed == 0

    def test_tmdl_validator(self) -> bool:
        """Test TMDL structure validator."""
        # Create temporary test structure
        import tempfile
        import shutil

        passed = 0
        failed = 0

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)

            # Test 1: Valid structure
            valid_dir = temp_path / "valid_project" / "definition"
            valid_dir.mkdir(parents=True)
            (valid_dir / "tables").mkdir()

            # Create model.tmdl
            (valid_dir / "model.tmdl").write_text("""
model Model
    culture: en-US
    defaultPowerBIDataSourceVersion: powerBI_V3
""")

            # Create a table
            (valid_dir / "tables" / "Sales.tmdl").write_text("""
table 'Sales'
    lineageTag: sales-table

    column 'Amount'
        dataType: double
        sourceColumn: Amount
        summarizeBy: sum

    measure 'Total Sales'
        expression: ```
            SUM(Sales[Amount])
            ```
""")

            validator = TmdlValidator()
            result = validator.validate(temp_path / "valid_project")

            if result.is_valid:
                passed += 1
                if self.verbose:
                    print("      PASS: Valid structure")
            else:
                failed += 1
                print("      FAIL: Valid structure - should be valid")
                for issue in result.issues:
                    print(f"            Issue: {issue.message}")

            # Test 2: Missing model.tmdl
            invalid_dir = temp_path / "invalid_project" / "definition"
            invalid_dir.mkdir(parents=True)
            (invalid_dir / "tables").mkdir()

            result2 = validator.validate(temp_path / "invalid_project")

            if not result2.is_valid:
                passed += 1
                if self.verbose:
                    print("      PASS: Missing model.tmdl detected")
            else:
                failed += 1
                print("      FAIL: Should detect missing model.tmdl")

        print(f"      Results: {passed} passed, {failed} failed")
        return failed == 0

    def validate_project(self, project_dir: Path) -> dict:
        """Validate an actual migration output project."""
        print(f"\nValidating project: {project_dir}")

        results = {
            'project': str(project_dir),
            'tmdl_valid': False,
            'issues': [],
        }

        # TMDL structure validation
        tmdl_valid, tmdl_issues = validate_tmdl_structure(project_dir)
        results['tmdl_valid'] = tmdl_valid
        results['tmdl_issues'] = [
            {'severity': i.severity, 'message': i.message, 'file': i.file_path}
            for i in tmdl_issues
        ]

        print(f"  TMDL Structure: {'VALID' if tmdl_valid else 'INVALID'}")
        if tmdl_issues:
            print(f"  Issues found: {len(tmdl_issues)}")
            for issue in tmdl_issues[:5]:
                print(f"    [{issue.severity}] {issue.file_path}: {issue.message}")

        return results


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(description="SAP BO Validation Test Suite")
    parser.add_argument("--project", "-p", help="Project directory to validate")
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")
    parser.add_argument("--output", "-o", help="Output JSON file for results")

    args = parser.parse_args()

    suite = ValidationTestSuite(verbose=args.verbose)

    if args.project:
        # Validate specific project
        project_dir = Path(args.project)
        if not project_dir.exists():
            print(f"Error: Project not found: {project_dir}")
            sys.exit(1)

        results = suite.validate_project(project_dir)

        if args.output:
            Path(args.output).write_text(json.dumps(results, indent=2))

        sys.exit(0 if results['tmdl_valid'] else 1)
    else:
        # Run all unit tests
        all_passed = suite.run_all_tests()

        if args.output:
            Path(args.output).write_text(json.dumps(suite.results, indent=2))

        sys.exit(0 if all_passed else 1)


if __name__ == "__main__":
    main()
