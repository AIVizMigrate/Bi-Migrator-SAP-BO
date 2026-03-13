"""
SAP BO Migrator Data Models

This module defines the data structures used throughout the migration process,
including both SAP BO source models and Power BI target models.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional
import uuid


class DataType(Enum):
    """Power BI data types."""
    STRING = "string"
    INT64 = "int64"
    DOUBLE = "double"
    DECIMAL = "decimal"
    BOOLEAN = "boolean"
    DATETIME = "dateTime"
    DATE = "dateTime"  # Power BI uses dateTime for dates
    TIME = "dateTime"  # Power BI uses dateTime for time
    BINARY = "binary"


class Cardinality(Enum):
    """Relationship cardinality types."""
    ONE_TO_ONE = "oneToOne"
    ONE_TO_MANY = "oneToMany"
    MANY_TO_ONE = "manyToOne"
    MANY_TO_MANY = "manyToMany"


class AggregationType(Enum):
    """Aggregation types for measures."""
    NONE = "none"
    SUM = "sum"
    COUNT = "count"
    AVERAGE = "average"
    MIN = "min"
    MAX = "max"
    DISTINCT_COUNT = "distinctCount"


class CrossFilterDirection(Enum):
    """Cross filter direction for relationships."""
    SINGLE = "singleDirection"
    BOTH = "bothDirections"


# =============================================================================
# SAP BO Source Models
# =============================================================================

@dataclass
class BoConnection:
    """SAP BO Connection metadata."""
    name: str
    database_type: str  # sqlserver, oracle, postgresql, etc.
    server: str
    database: str
    schema: Optional[str] = None
    connection_string: Optional[str] = None
    driver: Optional[str] = None
    port: Optional[int] = None


@dataclass
class BoColumn:
    """SAP BO Table Column."""
    name: str
    physical_name: str
    data_type: str  # Raw SAP BO type string
    description: Optional[str] = None
    is_key: bool = False
    is_nullable: bool = True
    source_table: Optional[str] = None
    format: Optional[str] = None  # Format string for display


@dataclass
class BoTable:
    """SAP BO Physical Table."""
    name: str
    physical_name: str
    schema: Optional[str] = None
    columns: list["BoColumn"] = field(default_factory=list)
    is_derived: bool = False
    sql_expression: Optional[str] = None  # For derived tables
    alias: Optional[str] = None
    description: Optional[str] = None
    query_parameters: list["BoQueryParameter"] = field(default_factory=list)


@dataclass
class BoJoin:
    """SAP BO Join definition."""
    name: str
    left_table: str
    left_column: str
    right_table: str
    right_column: str
    cardinality: str = "N:1"  # Raw SAP BO cardinality
    outer_join_type: Optional[str] = None  # 'left', 'right', 'full', None


@dataclass
class BoObject:
    """SAP BO Business Object (dimension or measure)."""
    name: str
    expression: str
    data_type: str
    object_type: str  # 'dimension', 'measure', 'detail', 'filter'
    description: Optional[str] = None
    aggregation: Optional[str] = None
    folder_path: Optional[str] = None
    format_string: Optional[str] = None
    qualification: Optional[str] = None  # 'dimension', 'measure', 'detail'


@dataclass
class BoHierarchy:
    """SAP BO Hierarchy definition."""
    name: str
    levels: list[str]  # List of object names in order
    description: Optional[str] = None


@dataclass
class BoQueryParameter:
    """SQL query parameter binding extracted from a report dataset."""
    name: str
    prompt_name: Optional[str] = None
    expression: Optional[str] = None


@dataclass
class BoFilter:
    """SAP BO Filter/Condition definition."""
    name: str
    expression: str
    description: Optional[str] = None
    is_mandatory: bool = False
    data_type: Optional[str] = None
    default_value: Optional[str] = None
    valid_values: list[str] = field(default_factory=list)
    allow_multiple: bool = False


@dataclass
class BoUniverse:
    """Complete SAP BO Universe model."""
    name: str
    description: Optional[str] = None
    connection: Optional[BoConnection] = None
    tables: list[BoTable] = field(default_factory=list)
    joins: list[BoJoin] = field(default_factory=list)
    objects: list[BoObject] = field(default_factory=list)
    hierarchies: list[BoHierarchy] = field(default_factory=list)
    filters: list[BoFilter] = field(default_factory=list)

    # Metadata
    version: Optional[str] = None
    created_by: Optional[str] = None
    modified_date: Optional[str] = None
    file_type: Optional[str] = None  # 'unx' or 'unv'


# =============================================================================
# Power BI Target Models
# =============================================================================

def generate_lineage_tag() -> str:
    """Generate a unique lineage tag for Power BI objects."""
    return str(uuid.uuid4()).replace("-", "")[:32]


@dataclass
class PbiColumn:
    """Power BI Column definition."""
    name: str
    data_type: DataType
    source_column: Optional[str] = None
    expression: Optional[str] = None  # For calculated columns
    format_string: Optional[str] = None
    display_folder: Optional[str] = None
    is_hidden: bool = False
    summarize_by: AggregationType = AggregationType.NONE
    lineage_tag: str = field(default_factory=generate_lineage_tag)
    description: Optional[str] = None
    is_key: bool = False


@dataclass
class PbiMeasure:
    """Power BI Measure definition."""
    name: str
    expression: str  # DAX expression
    format_string: Optional[str] = None
    display_folder: Optional[str] = None
    description: Optional[str] = None
    is_hidden: bool = False
    lineage_tag: str = field(default_factory=generate_lineage_tag)


@dataclass
class PbiPartition:
    """Power BI Table Partition (M-Query source)."""
    name: str
    source: str  # M-Query code
    mode: str = "import"  # 'import' or 'directQuery'
    source_type: str = "m"  # 'm' for M-Query


@dataclass
class PbiExpression:
    """Power BI M expression definition, typically used for parameters."""
    name: str
    expression: str
    expression_identifier: Optional[str] = None
    description: Optional[str] = None
    is_parameter_query: bool = False
    pq_type: str = "Any"
    parameter_values_column: Optional[str] = None
    result_type: Optional[str] = None


@dataclass
class PbiTable:
    """Power BI Table definition."""
    name: str
    columns: list[PbiColumn] = field(default_factory=list)
    measures: list[PbiMeasure] = field(default_factory=list)
    partitions: list[PbiPartition] = field(default_factory=list)
    is_hidden: bool = False
    lineage_tag: str = field(default_factory=generate_lineage_tag)
    description: Optional[str] = None


@dataclass
class PbiRelationship:
    """Power BI Relationship definition."""
    name: str
    from_table: str
    from_column: str
    to_table: str
    to_column: str
    cardinality: Cardinality = Cardinality.MANY_TO_ONE
    cross_filter_direction: CrossFilterDirection = CrossFilterDirection.SINGLE
    is_active: bool = True


@dataclass
class PbiModel:
    """Complete Power BI Model."""
    name: str
    tables: list[PbiTable] = field(default_factory=list)
    relationships: list[PbiRelationship] = field(default_factory=list)
    expressions: list[PbiExpression] = field(default_factory=list)
    description: Optional[str] = None

    # Metadata
    culture: str = "en-US"
    compatibility_level: int = 1567
    default_power_bi_data_source_version: str = "powerBI_V3"


# =============================================================================
# Migration Result Models
# =============================================================================

@dataclass
class ConversionResult:
    """Result of expression conversion."""
    dax_expression: str
    confidence: float = 1.0  # 0.0 to 1.0
    warnings: list[str] = field(default_factory=list)
    used_llm: bool = False
    used_api: bool = False  # Whether DAX API was used for AI-powered conversion
    original_expression: str = ""


@dataclass
class MigrationWarning:
    """Warning generated during migration."""
    code: str
    message: str
    source_object: Optional[str] = None
    details: Optional[str] = None


@dataclass
class MigrationError:
    """Error generated during migration."""
    code: str
    message: str
    source_object: Optional[str] = None
    details: Optional[str] = None
    is_fatal: bool = False


@dataclass
class MigrationResult:
    """Result of a migration operation."""
    success: bool = False
    status: str = ""  # 'success', 'partial', 'error'
    output_path: Optional[str] = None
    source_file: Optional[str] = None
    model_name: Optional[str] = None
    tables_count: int = 0
    columns_count: int = 0
    measures_count: int = 0
    relationships_count: int = 0
    warnings: list[MigrationWarning] = field(default_factory=list)
    errors: list[MigrationError] = field(default_factory=list)
    duration_seconds: float = 0.0
    generated_files: list[str] = field(default_factory=list)
