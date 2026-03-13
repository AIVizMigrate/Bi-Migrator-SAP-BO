#!/usr/bin/env python3
"""
API Test Suite for SAP BO Migrator

Tests the public API functions and classes.

Usage:
    python tests/test_api.py
    python tests/test_api.py --verbose
"""

import argparse
import sys
import tempfile
from pathlib import Path

# Add parent to path
sys.path.insert(0, str(Path(__file__).parent.parent))


class ApiTestSuite:
    """Test suite for public API."""

    def __init__(self, verbose: bool = False):
        self.verbose = verbose
        self.results = []

    def run_all_tests(self) -> bool:
        """Run all API tests."""
        print("\n" + "=" * 60)
        print("SAP BO Migrator API Test Suite")
        print("=" * 60)

        all_passed = True

        # Test imports
        print("\n[1/5] Testing imports...")
        import_passed = self.test_imports()
        all_passed = all_passed and import_passed
        print(f"      {'PASSED' if import_passed else 'FAILED'}")

        # Test Settings
        print("\n[2/5] Testing Settings...")
        settings_passed = self.test_settings()
        all_passed = all_passed and settings_passed
        print(f"      {'PASSED' if settings_passed else 'FAILED'}")

        # Test data models
        print("\n[3/5] Testing data models...")
        models_passed = self.test_models()
        all_passed = all_passed and models_passed
        print(f"      {'PASSED' if models_passed else 'FAILED'}")

        # Test converters
        print("\n[4/5] Testing converters...")
        converters_passed = self.test_converters()
        all_passed = all_passed and converters_passed
        print(f"      {'PASSED' if converters_passed else 'FAILED'}")

        # Test SapBoMigrator class
        print("\n[5/5] Testing SapBoMigrator class...")
        migrator_passed = self.test_migrator_class()
        all_passed = all_passed and migrator_passed
        print(f"      {'PASSED' if migrator_passed else 'FAILED'}")

        print("\n" + "=" * 60)
        print(f"Overall: {'ALL TESTS PASSED' if all_passed else 'SOME TESTS FAILED'}")
        print("=" * 60)

        return all_passed

    def test_imports(self) -> bool:
        """Test that all public API imports work."""
        passed = 0
        failed = 0

        imports_to_test = [
            (
                "sap_bo_migrator",
                [
                    "migrate_single_universe",
                    "migrate_crystal_report",
                    "SapBoMigrator",
                    "MigrationResult",
                ],
            ),
            ("sap_bo_migrator.models", ["BoUniverse", "PbiModel", "DataType", "Cardinality"]),
            ("sap_bo_migrator.config", ["Settings", "load_settings"]),
            ("sap_bo_migrator.parsers", ["UnxParser", "UnvParser", "CrystalReportParser"]),
            ("sap_bo_migrator.converters", ["ExpressionConverter", "FunctionMapper", "DatatypeMapper"]),
            ("sap_bo_migrator.generators", ["TmdlGenerator", "ModelGenerator"]),
            ("sap_bo_migrator.validators", ["DaxValidator", "RelationshipValidator", "TmdlValidator"]),
        ]

        for module_name, attrs in imports_to_test:
            try:
                module = __import__(module_name, fromlist=attrs)
                for attr in attrs:
                    if not hasattr(module, attr):
                        failed += 1
                        print(f"      FAIL: {module_name}.{attr} not found")
                    else:
                        passed += 1
                        if self.verbose:
                            print(f"      PASS: {module_name}.{attr}")
            except ImportError as e:
                failed += 1
                print(f"      FAIL: Import {module_name} failed: {e}")

        print(f"      Results: {passed} passed, {failed} failed")
        return failed == 0

    def test_settings(self) -> bool:
        """Test Settings class functionality."""
        passed = 0
        failed = 0

        try:
            from sap_bo_migrator.config import Settings, load_settings

            # Test default settings
            settings = Settings()
            if settings.parser.max_file_size_mb == 100:
                passed += 1
                if self.verbose:
                    print("      PASS: Default settings")
            else:
                failed += 1
                print("      FAIL: Default settings incorrect")

            # Test from_dict
            custom = Settings.from_dict({
                'parser': {'max_file_size_mb': 200},
                'verbose': True,
            })
            if custom.verbose:
                passed += 1
                if self.verbose:
                    print("      PASS: Settings from_dict")
            else:
                failed += 1
                print("      FAIL: Settings from_dict")

            # Test to_dict
            d = settings.to_dict()
            if 'parser' in d and 'converter' in d:
                passed += 1
                if self.verbose:
                    print("      PASS: Settings to_dict")
            else:
                failed += 1
                print("      FAIL: Settings to_dict")

            # Test load_settings
            loaded = load_settings()
            if isinstance(loaded, Settings):
                passed += 1
                if self.verbose:
                    print("      PASS: load_settings")
            else:
                failed += 1
                print("      FAIL: load_settings")

        except Exception as e:
            failed += 1
            print(f"      FAIL: Exception: {e}")

        print(f"      Results: {passed} passed, {failed} failed")
        return failed == 0

    def test_models(self) -> bool:
        """Test data model classes."""
        passed = 0
        failed = 0

        try:
            from sap_bo_migrator.models import (
                BoUniverse, BoTable, BoColumn, BoJoin, BoObject,
                PbiModel, PbiTable, PbiColumn, PbiMeasure, PbiRelationship,
                DataType, Cardinality, MigrationResult,
            )

            # Test BoUniverse
            universe = BoUniverse(name="Test Universe")
            if universe.name == "Test Universe":
                passed += 1
                if self.verbose:
                    print("      PASS: BoUniverse")
            else:
                failed += 1

            # Test BoTable
            table = BoTable(name="Sales", columns=[])
            if table.name == "Sales":
                passed += 1
                if self.verbose:
                    print("      PASS: BoTable")
            else:
                failed += 1

            # Test PbiModel
            model = PbiModel(name="Test Model", tables=[], relationships=[])
            if model.name == "Test Model":
                passed += 1
                if self.verbose:
                    print("      PASS: PbiModel")
            else:
                failed += 1

            # Test DataType enum
            if DataType.STRING.value == "string":
                passed += 1
                if self.verbose:
                    print("      PASS: DataType enum")
            else:
                failed += 1

            # Test MigrationResult
            result = MigrationResult(success=True, output_path="/test")
            if result.success:
                passed += 1
                if self.verbose:
                    print("      PASS: MigrationResult")
            else:
                failed += 1

        except Exception as e:
            failed += 1
            print(f"      FAIL: Exception: {e}")

        print(f"      Results: {passed} passed, {failed} failed")
        return failed == 0

    def test_converters(self) -> bool:
        """Test converter classes."""
        passed = 0
        failed = 0

        try:
            from sap_bo_migrator.converters import (
                ExpressionConverter,
                FunctionMapper,
                DatatypeMapper,
                JoinConverter,
            )
            from sap_bo_migrator.models import DataType, BoJoin

            # Test FunctionMapper
            mapper = FunctionMapper()
            if mapper.is_known_function("SUM"):
                passed += 1
                if self.verbose:
                    print("      PASS: FunctionMapper.is_known_function")
            else:
                failed += 1

            dax = mapper.map_function("sum", ["Sales[Amount]"])
            if "SUM" in dax:
                passed += 1
                if self.verbose:
                    print("      PASS: FunctionMapper.map_function")
            else:
                failed += 1

            # Test DatatypeMapper
            dt = DatatypeMapper.map_type("varchar")
            if dt == DataType.STRING:
                passed += 1
                if self.verbose:
                    print("      PASS: DatatypeMapper.map_type")
            else:
                failed += 1

            tmdl_type = DatatypeMapper.get_tmdl_type(DataType.INT64)
            if tmdl_type == "int64":
                passed += 1
                if self.verbose:
                    print("      PASS: DatatypeMapper.get_tmdl_type")
            else:
                failed += 1

            # Test ExpressionConverter
            converter = ExpressionConverter()
            result = converter.convert(
                expression="Sum(Sales.Amount)",
                table_name="Sales",
            )
            if result.dax_expression:
                passed += 1
                if self.verbose:
                    print("      PASS: ExpressionConverter.convert")
            else:
                failed += 1

            # Test JoinConverter
            join_converter = JoinConverter()
            join = BoJoin(
                name="SalesProducts",
                left_table="Sales",
                left_column="ProductID",
                right_table="Products",
                right_column="ProductID",
                cardinality="N:1",
            )
            rel = join_converter.convert(join)
            if rel.from_table and rel.to_table:
                passed += 1
                if self.verbose:
                    print("      PASS: JoinConverter.convert")
            else:
                failed += 1

        except Exception as e:
            failed += 1
            print(f"      FAIL: Exception: {e}")
            import traceback
            traceback.print_exc()

        print(f"      Results: {passed} passed, {failed} failed")
        return failed == 0

    def test_migrator_class(self) -> bool:
        """Test SapBoMigrator class."""
        passed = 0
        failed = 0

        try:
            from sap_bo_migrator import SapBoMigrator
            from sap_bo_migrator.config import Settings

            # Test instantiation
            migrator = SapBoMigrator()
            if migrator is not None:
                passed += 1
                if self.verbose:
                    print("      PASS: SapBoMigrator instantiation")
            else:
                failed += 1

            # Test with settings
            settings = Settings()
            settings.verbose = True
            migrator2 = SapBoMigrator(settings=settings)
            if migrator2.settings.verbose:
                passed += 1
                if self.verbose:
                    print("      PASS: SapBoMigrator with settings")
            else:
                failed += 1

            # Test with progress callback
            progress_called = []

            def progress_cb(phase, percent, message):
                progress_called.append((phase, percent, message))

            migrator3 = SapBoMigrator(progress_callback=progress_cb)
            if migrator3.logger.callback is not None:
                passed += 1
                if self.verbose:
                    print("      PASS: SapBoMigrator with progress callback")
            else:
                failed += 1

        except Exception as e:
            failed += 1
            print(f"      FAIL: Exception: {e}")
            import traceback
            traceback.print_exc()

        print(f"      Results: {passed} passed, {failed} failed")
        return failed == 0


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(description="SAP BO API Test Suite")
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")

    args = parser.parse_args()

    suite = ApiTestSuite(verbose=args.verbose)
    all_passed = suite.run_all_tests()

    sys.exit(0 if all_passed else 1)


if __name__ == "__main__":
    main()
