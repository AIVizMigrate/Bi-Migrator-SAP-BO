"""
Table Generator for SAP BO to Power BI conversion.

Generates Power BI table definitions from SAP BO tables and objects.
"""

import re
from typing import Optional

from ..common.parameter_utils import (
    coerce_parameter_literal,
    is_numeric_parameter_type,
    parameter_expression_name,
    parameter_table_name,
    sanitize_parameter_name,
)
from ..models import (
    BoFilter,
    BoTable,
    BoColumn,
    BoObject,
    BoConnection,
    BoQueryParameter,
    PbiTable,
    PbiColumn,
    PbiExpression,
    PbiMeasure,
    PbiPartition,
    DataType,
)
from ..converters import ExpressionConverter, DatatypeMapper
from ..common.calculation_utils import is_actual_calculation
from ..common.log_utils import log_debug, log_warning


class TableGenerator:
    """
    Generates Power BI tables from SAP BO components.
    """

    def __init__(
        self,
        expression_converter: Optional[ExpressionConverter] = None,
        config: Optional[dict] = None,
    ):
        """
        Initialize the table generator.

        Args:
            expression_converter: Expression converter instance
            config: Optional configuration
        """
        self.expression_converter = expression_converter or ExpressionConverter()
        self.config = config or {}

    def generate_from_bo_table(
        self,
        bo_table: BoTable,
        connection: Optional[BoConnection] = None,
        filters: Optional[list[BoFilter]] = None,
    ) -> PbiTable:
        """
        Generate a Power BI table from a SAP BO table.

        Args:
            bo_table: SAP BO table definition
            connection: Optional connection info for partition generation

        Returns:
            Power BI table definition
        """
        log_debug(f"Generating table: {bo_table.name}")

        # Convert columns
        columns = [
            self._convert_column(col, bo_table.name)
            for col in bo_table.columns
        ]

        # Generate partition
        partition = self._generate_partition(bo_table, connection, filters)

        return PbiTable(
            name=self._sanitize_name(bo_table.name),
            columns=columns,
            measures=[],  # Measures added separately
            partitions=[partition] if partition else [],
            description=bo_table.description,
        )

    def _convert_column(
        self,
        bo_column: BoColumn,
        table_name: str,
    ) -> PbiColumn:
        """Convert a SAP BO column to Power BI column."""
        # Map data type
        data_type = DatatypeMapper.map_type(bo_column.data_type)

        # Determine if column should be hidden
        is_hidden = bo_column.is_key or (
            self.config.get('hide_key_columns', False) and bo_column.is_key
        )

        # Get summarize behavior
        summarize_by = DatatypeMapper.get_summarize_by(data_type)

        # Get format string
        format_string = DatatypeMapper.get_format_string(
            data_type,
            bo_column.format,
        )

        return PbiColumn(
            name=self._sanitize_name(bo_column.name),
            data_type=data_type,
            source_column=bo_column.name,
            is_hidden=is_hidden,
            format_string=format_string,
            summarize_by=summarize_by,
            description=bo_column.description,
        )

    def _generate_partition(
        self,
        bo_table: BoTable,
        connection: Optional[BoConnection],
        filters: Optional[list[BoFilter]] = None,
    ) -> Optional[PbiPartition]:
        """
        Generate a Power BI partition for data loading.

        Creates an M-Query expression based on the connection type.
        """
        if not connection:
            # Generate a basic partition without connection details
            return PbiPartition(
                name=f"{bo_table.name}_Partition",
                source_type="m",
                source=self._generate_placeholder_mquery(bo_table),
            )

        # Generate M-Query based on connection type
        m_query = self._generate_mquery(bo_table, connection, filters)

        return PbiPartition(
            name=f"{bo_table.name}_Partition",
            source_type="m",
            source=m_query,
        )

    def _generate_mquery(
        self,
        bo_table: BoTable,
        connection: BoConnection,
        filters: Optional[list[BoFilter]] = None,
    ) -> str:
        """
        Generate M-Query for data loading.

        Creates Power Query expression based on the SAP BO
        connection type and table definition.
        """
        conn_type = (connection.database_type or '').lower()

        if 'oracle' in conn_type:
            return self._generate_oracle_mquery(bo_table, connection, filters)
        elif 'sql' in conn_type or 'sqlserver' in conn_type:
            return self._generate_sqlserver_mquery(bo_table, connection, filters)
        elif 'hana' in conn_type:
            return self._generate_hana_mquery(bo_table, connection, filters)
        else:
            return self._generate_odbc_mquery(bo_table, connection, filters)

    def _generate_oracle_mquery(
        self,
        bo_table: BoTable,
        connection: BoConnection,
        filters: Optional[list[BoFilter]] = None,
    ) -> str:
        """Generate M-Query for Oracle connection using Value.NativeQuery."""
        return self._build_native_query_mquery(
            bo_table=bo_table,
            connection=connection,
            source_expression=f'Oracle.Database("{connection.server or "SERVER"}")',
            filters=filters,
        )

    def _generate_sqlserver_mquery(
        self,
        bo_table: BoTable,
        connection: BoConnection,
        filters: Optional[list[BoFilter]] = None,
    ) -> str:
        """Generate M-Query for SQL Server connection using Value.NativeQuery."""
        database = connection.database or "DATABASE"
        return self._build_native_query_mquery(
            bo_table=bo_table,
            connection=connection,
            source_expression=f'Sql.Database("{connection.server or "SERVER"}", "{database}")',
            filters=filters,
        )

    def _generate_hana_mquery(
        self,
        bo_table: BoTable,
        connection: BoConnection,
        filters: Optional[list[BoFilter]] = None,
    ) -> str:
        """Generate M-Query for SAP HANA connection using Value.NativeQuery."""
        return self._build_native_query_mquery(
            bo_table=bo_table,
            connection=connection,
            source_expression=f'SapHana.Database("{connection.server or "SERVER"}")',
            filters=filters,
        )

    def _generate_odbc_mquery(
        self,
        bo_table: BoTable,
        connection: BoConnection,
        filters: Optional[list[BoFilter]] = None,
    ) -> str:
        """Generate generic ODBC M-Query using Value.NativeQuery."""
        return self._build_native_query_mquery(
            bo_table=bo_table,
            connection=connection,
            source_expression=f'Odbc.DataSource("DSN={connection.name or "DSN"}")',
            filters=filters,
        )

    def _generate_placeholder_mquery(self, bo_table: BoTable) -> str:
        """Generate placeholder M-Query when no connection info available."""
        return f'''let
    // TODO: Configure data source connection
    // Example:
    // Source = Sql.Database("SERVER", "DATABASE"),
    // Query = Value.NativeQuery(Source, "SELECT * FROM {bo_table.name}", null, [EnableFolding=true])
    Source = #table({{}}, {{}})
in
    Source'''

    def _get_native_query(
        self,
        bo_table: BoTable,
        connection: BoConnection,
    ) -> str:
        """Return either the derived-table SQL or a basic physical table query."""
        if bo_table.is_derived and bo_table.sql_expression:
            return bo_table.sql_expression

        conn_type = (connection.database_type or "").lower()
        if "oracle" in conn_type:
            schema = bo_table.schema or connection.database or "SCHEMA"
            return f'SELECT * FROM "{schema}"."{bo_table.name}"'
        if "hana" in conn_type:
            schema = bo_table.schema or connection.database or "SCHEMA"
            return f'SELECT * FROM "{schema}"."{bo_table.name}"'
        if "sql" in conn_type:
            schema = bo_table.schema or "dbo"
            return f"SELECT * FROM [{schema}].[{bo_table.name}]"

        schema = bo_table.schema or connection.database or "SCHEMA"
        return f'SELECT * FROM "{schema}"."{bo_table.name}"'

    def generate_parameter_tables(self, filters: list[BoFilter]) -> list[PbiTable]:
        """Generate hidden lookup tables used to back Power BI parameters."""
        parameter_tables: list[PbiTable] = []
        for filter_def in filters or []:
            table_name = parameter_table_name(filter_def.name)
            numeric = is_numeric_parameter_type(filter_def.data_type)
            values = self._get_parameter_values(filter_def)
            data_type = self._get_parameter_data_type(filter_def)

            table = PbiTable(
                name=table_name,
                columns=[
                    PbiColumn(
                        name="Value",
                        data_type=data_type,
                        source_column="Value",
                        is_hidden=False,
                        summarize_by="none",
                    )
                ],
                measures=[],
                partitions=[
                    PbiPartition(
                        name=f"{table_name}_Partition",
                        source=self._build_parameter_table_mquery(values, numeric=numeric),
                        mode="import",
                        source_type="m",
                    )
                ],
                is_hidden=True,
                description=filter_def.description or f"Parameter lookup for {filter_def.name}",
            )
            parameter_tables.append(table)

        return parameter_tables

    def generate_parameter_expressions(self, filters: list[BoFilter]) -> list[PbiExpression]:
        """Generate Power Query parameter expressions for SQL-bound prompts."""
        expressions: list[PbiExpression] = []
        for filter_def in filters or []:
            numeric = is_numeric_parameter_type(filter_def.data_type)
            default_value = self._get_parameter_default(filter_def)
            expressions.append(
                PbiExpression(
                    name=parameter_expression_name(filter_def.name),
                    expression=coerce_parameter_literal(default_value, numeric=numeric),
                    expression_identifier=parameter_table_name(filter_def.name),
                    description=filter_def.description,
                    is_parameter_query=True,
                    pq_type="Any",
                    parameter_values_column=f"{parameter_table_name(filter_def.name)}.Value",
                    result_type="Number" if numeric else "Text",
                )
            )
        return expressions

    def _build_native_query_mquery(
        self,
        bo_table: BoTable,
        connection: BoConnection,
        source_expression: str,
        filters: Optional[list[BoFilter]] = None,
    ) -> str:
        """Generate a native-query M expression, binding report prompts when available."""
        query = self._get_native_query(bo_table, connection)
        escaped_query = query.replace('"', '""')
        resolved_bindings, unresolved = self._resolve_query_parameter_bindings(
            bo_table,
            filters or [],
        )

        if unresolved:
            log_warning(
                f"Dataset '{bo_table.name}' has unresolved query parameters: "
                f"{', '.join(param.name for param in unresolved)}"
            )

        if not resolved_bindings:
            return f'''let
    Source = {source_expression},
    Query = Value.NativeQuery(Source, "{escaped_query}", null, [EnableFolding=true])
in
    Query'''

        record_entries = []
        for query_param, filter_def in resolved_bindings:
            record_key = self._format_m_record_key(
                self._strip_query_parameter_prefix(query_param.name)
            )
            record_entries.append(
                f"            {record_key} = {parameter_expression_name(filter_def.name)}"
            )

        parameter_record = ",\n".join(record_entries)
        return f'''let
    Source = {source_expression},
    Query = Value.NativeQuery(
        Source,
        "{escaped_query}",
        [
{parameter_record}
        ],
        [EnableFolding=true]
    )
in
    Query'''

    def _resolve_query_parameter_bindings(
        self,
        bo_table: BoTable,
        filters: list[BoFilter],
    ) -> tuple[list[tuple[BoQueryParameter, BoFilter]], list[BoQueryParameter]]:
        """Match dataset query parameters to parsed report parameters."""
        filter_lookup: dict[str, BoFilter] = {}
        for filter_def in filters:
            filter_lookup[(filter_def.name or "").casefold()] = filter_def
            filter_lookup[sanitize_parameter_name(filter_def.name).casefold()] = filter_def

        resolved: list[tuple[BoQueryParameter, BoFilter]] = []
        unresolved: list[BoQueryParameter] = []
        seen_filter_names: set[str] = set()

        for query_param in bo_table.query_parameters or []:
            candidates = [
                query_param.prompt_name,
                self._strip_query_parameter_prefix(query_param.name),
            ]
            match = None
            for candidate in candidates:
                if not candidate:
                    continue
                match = filter_lookup.get(candidate.casefold())
                if not match:
                    match = filter_lookup.get(sanitize_parameter_name(candidate).casefold())
                if match:
                    break

            if not match:
                unresolved.append(query_param)
                continue

            dedupe_key = f"{query_param.name.casefold()}::{match.name.casefold()}"
            if dedupe_key in seen_filter_names:
                continue
            seen_filter_names.add(dedupe_key)
            resolved.append((query_param, match))

        return resolved, unresolved

    def _get_parameter_values(self, filter_def: BoFilter) -> list[str]:
        """Return the values to materialize in the lookup table."""
        values = [str(value) for value in (filter_def.valid_values or []) if value not in (None, "")]
        if values:
            return values
        default_value = self._get_parameter_default(filter_def)
        return [str(default_value)]

    def _get_parameter_default(self, filter_def: BoFilter) -> str:
        """Return the default/current value for a prompt."""
        if filter_def.default_value not in (None, ""):
            return str(filter_def.default_value)
        valid_values = filter_def.valid_values or []
        if valid_values:
            return str(valid_values[0])
        return ""

    def _get_parameter_data_type(self, filter_def: BoFilter) -> DataType:
        """Map a report parameter type into a Power BI column data type."""
        normalized = (filter_def.data_type or "").strip().lower()
        if normalized in {"integer", "int", "int32", "int64", "bigint", "smallint", "tinyint"}:
            return DataType.INT64
        if normalized in {"decimal", "double", "float", "numeric", "number"}:
            return DataType.DOUBLE
        if normalized in {"boolean", "bool"}:
            return DataType.BOOLEAN
        if normalized in {"datetime", "date", "time"}:
            return DataType.DATETIME
        return DataType.STRING

    def _build_parameter_table_mquery(self, values: list[str], *, numeric: bool) -> str:
        """Build a simple literal lookup table used for one report parameter."""
        row_literals = []
        for value in values or [""]:
            literal = coerce_parameter_literal(value, numeric=numeric)
            row_literals.append(f"{{{literal}}}")
        rows = ", ".join(row_literals)

        return f'''let
    Source = #table({{"Value"}}, {{{rows}}})
in
    Source'''

    @staticmethod
    def _strip_query_parameter_prefix(name: str) -> str:
        """Normalize SQL placeholder names like @Year into Year."""
        return re.sub(r"^[^A-Za-z0-9_]+", "", name or "")

    @staticmethod
    def _format_m_record_key(name: str) -> str:
        """Render an M record key, quoting when it is not a plain identifier."""
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name or ""):
            return name
        escaped = (name or "").replace('"', '""')
        return f'#"{escaped}"'

    def generate_measures_table(
        self,
        objects: list[BoObject],
        universe_name: str,
    ) -> PbiTable:
        """
        Generate a measures table from SAP BO business objects.

        Args:
            objects: List of SAP BO objects to convert
            universe_name: Name of source universe for table naming

        Returns:
            Power BI table containing measures
        """
        log_debug(f"Generating measures table from {len(objects)} objects")

        measures = []
        seen_names = set()  # Track seen measure names to avoid duplicates

        for obj in objects:
            try:
                measure = self._convert_object_to_measure(obj)
                if measure:
                    # Handle duplicate measure names
                    original_name = measure.name
                    if original_name in seen_names:
                        # Skip duplicates - they're likely key columns from different tables
                        log_debug(f"Skipping duplicate measure: {original_name}")
                        continue
                    seen_names.add(original_name)
                    measures.append(measure)
            except Exception as e:
                log_warning(f"Failed to convert object {obj.name}: {e}")

        # Create a measures-only table
        table_name = f"{self._sanitize_name(universe_name)}_Measures"

        return PbiTable(
            name=table_name,
            columns=[],  # Measures table has no columns
            measures=measures,
            partitions=[],  # No data partition needed
            description=f"Measures migrated from {universe_name}",
            is_hidden=True,  # Hide the table, expose only measures
        )

    def _is_actual_calculation(self, expression: str) -> bool:
        """
        Determine if an expression is an actual calculation vs simple column reference.

        Simple column references follow pattern: Database.Schema.Table.Column
        Actual calculations contain functions, operators, or complex expressions.

        Args:
            expression: The SAP BO expression to analyze

        Returns:
            True if expression is an actual calculation needing conversion
        """
        return is_actual_calculation(expression)

    def _convert_object_to_measure(
        self,
        obj: BoObject,
        table_name: str = "",
        column_mappings: Optional[dict[str, str]] = None,
        object_mappings: Optional[dict[str, str]] = None,
        return_conversion_info: bool = False,
    ) -> Optional[PbiMeasure] | tuple[Optional[PbiMeasure], bool]:
        """
        Convert a SAP BO object to a Power BI measure.

        Args:
            obj: SAP BO object definition
            return_conversion_info: If True, also return whether AI was used

        Returns:
            Power BI measure, or None if conversion not applicable.
            If return_conversion_info is True, returns tuple of (measure, used_ai)
        """
        if not obj.expression:
            log_debug(f"Skipping object {obj.name}: no expression")
            if return_conversion_info:
                return None, False
            return None

        # Skip simple column references - they're already columns in tables
        if not self._is_actual_calculation(obj.expression):
            log_debug(f"Skipping object {obj.name}: simple column reference")
            if return_conversion_info:
                return None, False
            return None

        # Convert the expression
        result = self.expression_converter.convert(
            expression=obj.expression,
            table_name=table_name,
            column_mappings=column_mappings,
            object_mappings=object_mappings,
            object_type="measure",
        )

        measure = self.build_measure_from_dax(obj, result.dax_expression)

        if return_conversion_info:
            # Check if AI/API was used for this conversion
            used_ai = getattr(result, 'used_api', False) or getattr(result, 'used_llm', False)
            return measure, used_ai

        return measure

    def _convert_object_to_calculated_column(
        self,
        obj: BoObject,
        table_name: str,
        column_mappings: Optional[dict[str, str]] = None,
        object_mappings: Optional[dict[str, str]] = None,
        return_conversion_info: bool = False,
    ) -> Optional[PbiColumn] | tuple[Optional[PbiColumn], bool]:
        """Convert a SAP BO object to a Power BI calculated column."""
        if not obj.expression:
            log_debug(f"Skipping object {obj.name}: no expression")
            if return_conversion_info:
                return None, False
            return None

        if not self._is_actual_calculation(obj.expression):
            log_debug(f"Skipping object {obj.name}: semantic alias only")
            if return_conversion_info:
                return None, False
            return None

        result = self.expression_converter.convert(
            expression=obj.expression,
            table_name=table_name,
            column_mappings=column_mappings,
            object_mappings=object_mappings,
            object_type="column",
        )

        column = self.build_calculated_column_from_dax(obj, result.dax_expression)

        if return_conversion_info:
            used_ai = getattr(result, 'used_api', False) or getattr(result, 'used_llm', False)
            return column, used_ai

        return column

    def build_measure_from_dax(self, obj: BoObject, dax_expression: str) -> PbiMeasure:
        """Create a Power BI measure from a pre-converted DAX expression."""
        format_string = self._get_measure_format(obj)
        return PbiMeasure(
            name=self._sanitize_name(obj.name),
            expression=dax_expression,
            format_string=format_string,
            description=obj.description or f"Converted from: {obj.expression}",
            display_folder=obj.folder_path,
        )

    def build_calculated_column_from_dax(self, obj: BoObject, dax_expression: str) -> PbiColumn:
        """Create a Power BI calculated column from a pre-converted DAX expression."""
        data_type = DatatypeMapper.map_type(obj.data_type)
        format_string = DatatypeMapper.get_format_string(data_type, obj.format_string)
        summarize_by = DatatypeMapper.get_summarize_by(data_type)

        column = PbiColumn(
            name=self._sanitize_name(obj.name),
            data_type=data_type,
            source_column=dax_expression,
            expression=dax_expression,
            format_string=format_string,
            summarize_by=summarize_by,
            description=obj.description or f"Converted from: {obj.expression}",
            display_folder=obj.folder_path,
        )
        column.is_calculated = True
        column.bo_name = obj.name
        column.formula_bo = obj.expression
        return column

    def _get_measure_format(self, obj: BoObject) -> str:
        """Determine format string for a measure."""
        obj_type = (obj.object_type or '').lower()
        agg = (obj.aggregation or '').lower()

        # Format based on aggregation/type hints
        if 'count' in agg or 'count' in obj_type:
            return '0'
        elif 'percent' in obj.name.lower() or 'ratio' in obj.name.lower():
            return '0.00%'
        elif 'amount' in obj.name.lower() or 'revenue' in obj.name.lower():
            return '$#,##0.00'
        else:
            return '#,##0.00'

    @staticmethod
    def _sanitize_name(name: str) -> str:
        """
        Sanitize a name for Power BI compatibility.

        Power BI has restrictions on object names.
        """
        if not name:
            return "Unnamed"

        # Remove or replace invalid characters
        result = name.strip()

        # Replace common problematic characters
        replacements = {
            '/': '_',
            '\\': '_',
            ':': '_',
            '*': '_',
            '?': '_',
            '"': '',
            '<': '',
            '>': '',
            '|': '_',
            '\n': ' ',
            '\r': ' ',
            '\t': ' ',
        }

        for old, new in replacements.items():
            result = result.replace(old, new)

        # Remove leading/trailing underscores
        result = result.strip('_')

        # Ensure not empty
        if not result:
            return "Unnamed"

        return result
