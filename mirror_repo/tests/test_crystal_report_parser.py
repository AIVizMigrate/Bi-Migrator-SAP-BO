import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from sap_bo_migrator import SapBoMigrator, migrate_crystal_report
from sap_bo_migrator.parsers import CrystalReportParser, get_parser_for_file


SAMPLE_DIR = Path(__file__).parent.parent / "input" / "Jayant" / "02Feb2026"
SAMPLE_RPT = SAMPLE_DIR / "Sales Report Crystal.rpt"
SAMPLE_RDL = SAMPLE_DIR / "Sales Report Paginated.rdl"


def test_get_parser_for_rpt_requires_both_crystal_inputs():
    try:
        get_parser_for_file(str(SAMPLE_RPT))
    except ValueError as exc:
        assert "requires both a .rpt and .rdl file" in str(exc)
    else:  # pragma: no cover - defensive
        raise AssertionError("Expected Crystal parser discovery to require both inputs")


def test_crystal_report_parser_combines_rpt_and_rdl():
    parser = CrystalReportParser(str(SAMPLE_RPT), str(SAMPLE_RDL))

    universe = parser.parse()

    assert universe.name == "Sales Report Crystal"
    assert universe.file_type == "crystal_reports"
    assert len(universe.tables) == 1
    assert universe.tables[0].name == "DataSet1"
    assert len(universe.tables[0].columns) == 26
    assert universe.connection is not None
    assert universe.connection.server == "CodehiveSAPBOSe"
    assert universe.connection.database == "AdventureWorksDW2019"
    assert len(universe.objects) == 27
    month_field = next(
        obj for obj in universe.objects
        if obj.name == "Month_" and "DataSet1.OrderDate" in obj.expression and '"MMMM"' in obj.expression
    )
    assert month_field.name == "Month_"
    assert len(universe.filters) == 1
    assert universe.filters[0].name == "year_"
    assert universe.filters[0].data_type == "String"
    assert universe.filters[0].default_value == "2011"
    assert universe.tables[0].query_parameters
    assert universe.tables[0].query_parameters[0].name == "@year"
    assert universe.tables[0].query_parameters[0].prompt_name == "year_"
    assert parser.get_warnings()


def test_migrate_crystal_report_generates_summary_artifacts(tmp_path):
    output_dir = tmp_path / "crystal_output"

    result = migrate_crystal_report(
        rpt_path=str(SAMPLE_RPT),
        rdl_path=str(SAMPLE_RDL),
        output_dir=output_dir,
    )

    assert result.success is True
    assert result.tables_count == 2
    assert result.columns_count == 28
    assert any(warning.code == "CRYSTAL_PARTIAL_SUPPORT" for warning in result.warnings)

    summary_path = output_dir / "MIGRATION_SUMMARY.json"
    assert summary_path.exists()
    report_parameters_path = output_dir / "extracted" / "report_parameters.json"
    assert report_parameters_path.exists()
    expressions_path = output_dir / "pbit" / "Model" / "expressions.tmdl"
    assert expressions_path.exists()
    data_table_path = output_dir / "pbit" / "Model" / "tables" / "DataSet1.tmdl"
    parameter_table_path = output_dir / "pbit" / "Model" / "tables" / "Parameter_year_.tmdl"
    assert data_table_path.exists()
    assert parameter_table_path.exists()

    expressions_tmdl = expressions_path.read_text(encoding="utf-8")
    assert "expression p_year_ = \"2011\"" in expressions_tmdl
    assert "parameterValuesColumn: Parameter_year_.Value" in expressions_tmdl

    data_table_tmdl = data_table_path.read_text(encoding="utf-8")
    assert "Value.NativeQuery(" in data_table_tmdl
    assert "year = p_year_" in data_table_tmdl

    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["migration"]["source_type"] == "crystal_reports"
    assert summary["migration"]["universe_name"] == "Sales Report Crystal"
    assert summary["source"]["tables"] == 1
    assert summary["output"]["tables"] == 2
    assert summary["calculations"]["converted_columns"] == 1


def test_single_file_migrate_rejects_rdl_path(tmp_path):
    result = SapBoMigrator().migrate(SAMPLE_RDL, tmp_path / "rdl_output")

    assert result.success is False
    assert result.errors
    assert "requires both a .rpt and .rdl file" in result.errors[0].message
