import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from sap_bo_migrator.converters import CalculationConverter, CalculationInfo, DaxApiConfig, ExpressionConverter
from sap_bo_migrator.extractors import MetadataExtractor
from sap_bo_migrator.generators import ModelGenerator
from sap_bo_migrator.main import _normalize_settings
from sap_bo_migrator.helpers import (
    CalculationReferenceResolver,
    CalculationSynchronizer,
)
from sap_bo_migrator.helpers.calculation_classifier import CalculationType
from sap_bo_migrator.models import (
    BoColumn,
    BoObject,
    BoTable,
    BoUniverse,
    DataType,
    PbiColumn,
    PbiTable,
)
from sap_bo_migrator.parsers import CalculatedFieldParser
from sap_bo_migrator.validators import validate_dax_expression, validate_dax_references, validate_tmdl_directory


def _build_pbi_table() -> PbiTable:
    return PbiTable(
        name="Sales",
        columns=[
            PbiColumn(name="Amount", data_type=DataType.DECIMAL, source_column="Amount"),
            PbiColumn(name="Type", data_type=DataType.STRING, source_column="Type"),
            PbiColumn(name="Quantity", data_type=DataType.INT64, source_column="Quantity"),
        ],
    )


def _build_universe(objects: list[BoObject]) -> BoUniverse:
    return BoUniverse(
        name="Sales Universe",
        tables=[
            BoTable(
                name="Sales",
                physical_name="Sales",
                columns=[
                    BoColumn(name="Amount", physical_name="Amount", data_type="decimal"),
                    BoColumn(name="Type", physical_name="Type", data_type="varchar"),
                    BoColumn(name="Quantity", physical_name="Quantity", data_type="int"),
                ],
            )
        ],
        objects=objects,
    )


def test_calculated_field_parser_filters_and_classifies_actual_calculations():
    parser = CalculatedFieldParser()
    universe = _build_universe(
        [
            BoObject(
                name="Net Sales",
                expression="SUM(Sales.Amount)",
                data_type="decimal",
                object_type="measure",
            ),
            BoObject(
                name="Category",
                expression="CASE WHEN Sales.Type = 'A' THEN 'Alpha' ELSE 'Other' END",
                data_type="string",
                object_type="dimension",
            ),
            BoObject(
                name="Alias Amount",
                expression="Sales.Amount",
                data_type="decimal",
                object_type="dimension",
            ),
            BoObject(
                name="Half Net Sales",
                expression="@Select(Net Sales) / 2",
                data_type="decimal",
                object_type="dimension",
            ),
        ]
    )

    parsed = parser.extract_calculations(universe, [_build_pbi_table()])

    assert {entry.obj.name for entry in parsed} == {"Net Sales", "Category", "Half Net Sales"}
    parsed_by_name = {entry.obj.name: entry for entry in parsed}

    assert parsed_by_name["Net Sales"].calculation_type == CalculationType.MEASURE
    assert parsed_by_name["Category"].calculation_type == CalculationType.CALCULATED_COLUMN
    assert parsed_by_name["Half Net Sales"].calculation_type == CalculationType.MEASURE
    assert parsed_by_name["Half Net Sales"].depends_on_measures is True
    assert parsed_by_name["Half Net Sales"].table_name == "Sales"


def test_calculation_converter_surfaces_measure_dependencies():
    resolver = CalculationReferenceResolver(
        table_columns_map={"Sales": {"Amount", "Type", "Quantity"}},
        all_calculation_names={"Net Sales", "Half Net Sales"},
        parameter_names=set(),
    )
    converter = CalculationConverter(
        config={},
        expression_converter=ExpressionConverter(config={}),
        reference_resolver=resolver,
    )

    dax_expression, dependency_info = converter.convert_to_dax_with_dependencies(
        calc_info=CalculationInfo(
            formula="@Select(Net Sales) / 2",
            caption="Half Net Sales",
            datatype="decimal",
            role="measure",
            internal_name="Half Net Sales",
            is_measure=True,
        ),
        table_name="Sales",
        measure_names={"Net Sales"},
    )

    assert dependency_info["depends_on_measures"] is True
    assert dependency_info["measure_deps"] == ["Net Sales"]
    assert "@Select" not in dax_expression
    assert "/ 2" in dax_expression or "/2" in dax_expression


def test_calculation_sync_updates_table_json(tmp_path):
    extracted_dir = tmp_path / "extracted"
    extracted_dir.mkdir()

    table_path = extracted_dir / "table_Sales.json"
    table_data = {
        "source_name": "Sales",
        "columns": [
            {
                "source_name": "Amount",
                "pbi_datatype": "decimal",
                "source_column": "Amount",
                "is_calculated": False,
            }
        ],
        "measures": [],
        "partitions": [],
    }
    table_path.write_text(json.dumps(table_data), encoding="utf-8")

    calculations_data = {
        "calculations": [
            {
                "TableName": "Sales",
                "FormulaCaptionBO": "Half Net Sales",
                "BOName": "Half Net Sales",
                "FormulaBO": "@Select(Net Sales) / 2",
                "FormulaTypeBO": "measure",
                "PowerBIName": "Half Net Sales",
                "FormulaDax": "[Net Sales] / 2",
                "Status": "converted",
                "DataType": "decimal",
            },
            {
                "TableName": "Sales",
                "FormulaCaptionBO": "Category",
                "BOName": "Category",
                "FormulaBO": "CASE WHEN Sales.Type = 'A' THEN 'Alpha' ELSE 'Other' END",
                "FormulaTypeBO": "calculated_column",
                "PowerBIName": "Category",
                "FormulaDax": 'IF(Sales[Type] = "A", "Alpha", "Other")',
                "Status": "converted",
                "DataType": "string",
            },
        ]
    }
    (extracted_dir / "calculations.json").write_text(
        json.dumps(calculations_data),
        encoding="utf-8",
    )

    stats = CalculationSynchronizer().sync_calculations_to_tables(extracted_dir)
    synced = json.loads(table_path.read_text(encoding="utf-8"))

    assert stats == {"Sales": 2}
    assert synced["measures"][0]["source_name"] == "Half Net Sales"
    calculated_columns = [column for column in synced["columns"] if column.get("is_calculated")]
    assert len(calculated_columns) == 1
    assert calculated_columns[0]["source_name"] == "Category"


def test_model_generator_exposes_calculation_conversion_records():
    universe = _build_universe(
        [
            BoObject(
                name="Net Sales",
                expression="SUM(Sales.Amount)",
                data_type="decimal",
                object_type="measure",
            ),
            BoObject(
                name="Category",
                expression="CASE WHEN Sales.Type = 'A' THEN 'Alpha' ELSE 'Other' END",
                data_type="string",
                object_type="dimension",
            ),
            BoObject(
                name="Alias Amount",
                expression="Sales.Amount",
                data_type="decimal",
                object_type="dimension",
            ),
        ]
    )

    generator = ModelGenerator(config={})
    model = generator.generate(universe)
    converted = generator.get_converted_calculations()

    assert len(model.tables) == 1
    assert {calc["name"] for calc in converted} == {"Net Sales", "Category"}
    converted_types = {calc["name"]: calc["formula_type"] for calc in converted}
    assert converted_types["Net Sales"] == "measure"
    assert converted_types["Category"] == "calculated_column"


def test_conversion_mapping_prefers_original_bo_name_for_lookup(tmp_path):
    extractor = MetadataExtractor(tmp_path / "extracted")
    source_objects = [
        BoObject(
            name="Category",
            expression="CASE WHEN Sales.Type = 'A' THEN 'Alpha' ELSE 'Other' END",
            data_type="string",
            object_type="dimension",
        )
    ]

    mapping_path = extractor.save_conversion_mapping(
        source_objects=source_objects,
        converted_calculations=[
            {
                "bo_name": "Category",
                "name": "Category Calc 2",
                "expression": 'IF(Sales[Type] = "A", "Alpha", "Other")',
                "table_name": "Sales",
                "formula_type": "calculated_column",
            }
        ],
    )

    data = json.loads(mapping_path.read_text(encoding="utf-8"))
    calculation = data["calculations"][0]

    assert calculation["TableName"] == "Sales"
    assert calculation["PowerBIName"] == "Category Calc 2"


def test_conversion_mapping_disambiguates_duplicate_bo_names_by_formula(tmp_path):
    extractor = MetadataExtractor(tmp_path / "extracted")
    source_objects = [
        BoObject(
            name="Flow Amount",
            expression="SUM(MTH.Amount)",
            data_type="decimal",
            object_type="measure",
        ),
        BoObject(
            name="Flow Amount",
            expression="SUM(MTD.Amount)",
            data_type="decimal",
            object_type="measure",
        ),
    ]

    mapping_path = extractor.save_conversion_mapping(
        source_objects=source_objects,
        converted_calculations=[
            {
                "bo_name": "Flow Amount",
                "formula_bo": "SUM(MTD.Amount)",
                "name": "Flow Amount MTD",
                "expression": "[Amount MTD]",
                "table_name": "MTD",
                "formula_type": "measure",
            },
            {
                "bo_name": "Flow Amount",
                "formula_bo": "SUM(MTH.Amount)",
                "name": "Flow Amount MTH",
                "expression": "[Amount MTH]",
                "table_name": "MTH",
                "formula_type": "measure",
            },
        ],
    )

    data = json.loads(mapping_path.read_text(encoding="utf-8"))
    calculations = data["calculations"]

    assert calculations[0]["TableName"] == "MTH"
    assert calculations[0]["PowerBIName"] == "Flow Amount MTH"
    assert calculations[1]["TableName"] == "MTD"
    assert calculations[1]["PowerBIName"] == "Flow Amount MTD"


def test_normalize_settings_uses_environment_dax_api_url_without_enable_flag(monkeypatch):
    monkeypatch.delenv("DAX_API_ENABLED", raising=False)
    monkeypatch.setenv("DAX_API_URL", "https://daxapidemo.azurewebsites.net")

    settings = _normalize_settings(None)

    assert settings.converter.use_dax_api is True
    assert settings.converter.dax_api_url == "https://daxapidemo.azurewebsites.net"


def test_dax_api_config_normalizes_root_url_to_sap_bo_endpoint():
    config = DaxApiConfig(base_url="https://daxapidemo.azurewebsites.net")

    assert config.base_url == "https://daxapidemo.azurewebsites.net/sap-bo"


def test_metadata_extractor_writes_migration_summary_artifacts(tmp_path):
    extractor = MetadataExtractor(tmp_path / "extracted")

    json_path, markdown_path = extractor.save_migration_summary(
        {
            "generated_at": "2026-03-09T12:00:00",
            "migration": {
                "success": True,
                "universe_name": "Sales Universe",
                "source_file": "input/POC/sales.unv",
                "source_type": "universe",
                "duration_seconds": 1.23,
            },
            "source": {
                "tables": 1,
                "columns": 3,
                "objects": 2,
                "joins": 1,
                "actual_calculations": 1,
            },
            "relationships": {
                "raw_joins": 1,
                "power_bi_relationships": 0,
                "joins_notes_available": True,
            },
            "output": {
                "tables": 1,
                "columns": 3,
                "measures": 1,
                "relationships": 0,
                "generated_files_count": 4,
                "synced_tables_count": 1,
                "synced_calculations_count": 1,
            },
            "calculations": {
                "converted_total": 1,
                "converted_measures": 1,
                "converted_columns": 0,
                "ai_converted": 1,
                "rule_based_converted": 0,
                "depends_on_measures": 0,
            },
            "validations": {
                "dax": {"status": "passed", "checked": 1, "valid": 1, "invalid": 0, "errors": 0},
                "tmdl": {"status": "passed", "files_checked": 3, "errors": 0, "warnings": 0},
            },
            "issues": {
                "warnings_count": 0,
                "errors_count": 0,
                "warnings": [],
                "errors": [],
            },
            "report_paths": {
                "joins_notes": str(tmp_path / "joins_notes.txt"),
                "dax_validation_report": str(tmp_path / "DAX_VALIDATION_REPORT.md"),
            },
        }
    )

    assert json_path.exists()
    assert markdown_path.exists()
    markdown = markdown_path.read_text(encoding="utf-8")
    assert "## Relationships" in markdown
    assert "## Validation" in markdown
    assert "joins_notes" in markdown


def test_validate_dax_references_writes_report(tmp_path):
    extracted_dir = tmp_path / "extracted"
    extracted_dir.mkdir()

    (extracted_dir / "table_Sales.json").write_text(
        json.dumps(
            {
                "source_name": "Sales",
                "columns": [
                    {"source_name": "Amount", "name": "Amount"},
                    {"source_name": "Type", "name": "Type"},
                ],
            }
        ),
        encoding="utf-8",
    )
    (extracted_dir / "calculations.json").write_text(
        json.dumps(
            {
                "calculations": [
                    {
                        "TableName": "Sales",
                        "FormulaCaptionBO": "Valid Calc",
                        "FormulaTypeBO": "measure",
                        "FormulaDax": "SUM(Sales[Amount])",
                    },
                    {
                        "TableName": "Sales",
                        "FormulaCaptionBO": "Invalid Calc",
                        "FormulaTypeBO": "measure",
                        "FormulaDax": "SUM(Missing[Amount])",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    report_path = tmp_path / "DAX_VALIDATION_REPORT.md"
    is_valid, results, _ = validate_dax_references(extracted_dir, report_path)

    assert is_valid is False
    assert len(results) == 2
    assert report_path.exists()
    report = report_path.read_text(encoding="utf-8")
    assert "Invalid References" in report
    assert "Invalid Calc" in report


def test_validate_dax_expression_does_not_treat_functions_as_table_names():
    is_valid, issues = validate_dax_expression(
        'IF(ISBLANK([KEY_ACCT]), "N", "Y")',
        known_tables={"DIM_DATE"},
        known_columns={"DIM_DATE": {"KEY_ACCT"}},
        current_table="DIM_DATE",
    )

    assert is_valid is True
    assert all("Unknown table" not in issue.message for issue in issues)


def test_tmdl_validator_accepts_unquoted_table_declaration(tmp_path):
    model_dir = tmp_path / "Model"
    tables_dir = model_dir / "tables"
    tables_dir.mkdir(parents=True)

    (model_dir / "model.tmdl").write_text("model Model\n", encoding="utf-8")
    (tables_dir / "Sales.tmdl").write_text(
        "table Sales\n\n    column 'Amount'\n        dataType: int64\n\n    measure 'Total' = ```SUM([Amount])```\n",
        encoding="utf-8",
    )

    result = validate_tmdl_directory(model_dir)

    assert result.is_valid is True
    assert result.tables_found == ["Sales"]
