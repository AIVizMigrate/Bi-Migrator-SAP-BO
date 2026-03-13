from pathlib import Path

import pytest

from sap_bo_migrator.parsers.unv_binary_parser import UnvBinaryParser


SAMPLE_UNV = (
    Path(__file__).parent.parent
    / "input"
    / "POC"
    / "GWMG Analytics - CG.unv"
)


@pytest.fixture(scope="module")
def parsed_universe():
    parser = UnvBinaryParser(SAMPLE_UNV)
    return parser.parse()


def test_binary_parser_extracts_schema_qualified_joins(parsed_universe):
    joins = {
        (join.left_table, join.left_column, join.right_table, join.right_column)
        for join in parsed_universe.joins
    }

    assert (
        "TCG_AST_FLOW_PRE_SPLT_DLY",
        "NUM_OFC",
        "TDIM_CG_ACC_MSTR",
        "NUM_OFC",
    ) in joins
    assert (
        "TCG_AST_FLOW_PRE_SPLT_DLY",
        "NUM_ACC",
        "TDIM_CG_ACC_MSTR",
        "NUM_ACC",
    ) in joins
    assert (
        "TCG_AST_FLOW_PRE_SPLT_DLY",
        "NUM_OFC",
        "EDW1_AE_BASEVIEW",
        "TDIM_CG_ACC_MSTR",
    ) not in joins


def test_binary_parser_uses_object_names_not_descriptions(parsed_universe):
    object_names = {obj.name for obj in parsed_universe.objects}
    pwm_tag = next(obj for obj in parsed_universe.objects if obj.name == "PWM FA TAG")
    job_title = next(obj for obj in parsed_universe.objects if obj.name == "Job Title")

    assert "Firmwide ID" in object_names
    assert "As defined by PWM Finance team" not in object_names
    assert "Description of the Job Code" not in object_names
    assert pwm_tag.description == "As defined by PWM Finance team"
    assert job_title.description == "Description of the Job Code"


def test_binary_parser_maps_string_columns_correctly(parsed_universe):
    table = next(table for table in parsed_universe.tables if table.name == "VEMPLOYEE_HIST")
    column_types = {column.name: column.data_type for column in table.columns}

    assert column_types["Name First"] == "string"
    assert column_types["Name Last"] == "string"
    assert column_types["FirmWide Id"] == "string"


def test_binary_parser_recovers_expected_volume(parsed_universe):
    assert len(parsed_universe.tables) >= 130
    assert len(parsed_universe.joins) >= 20
    assert len(parsed_universe.objects) >= 450
