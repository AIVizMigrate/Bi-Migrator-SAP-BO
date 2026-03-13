"""
Expression Converter for SAP BO to DAX conversion.

Converts SAP BO expressions (from business objects) to DAX expressions.
Supports optional AI-powered conversion via the BI-Migrator-DAX-API.
"""

import re
from dataclasses import dataclass, field
from typing import Optional, TYPE_CHECKING

from ..common.log_utils import log_debug, log_warning, log_info
from ..common.parameter_utils import parameter_table_name
from ..models import ConversionResult
from .function_mapper import FunctionMapper, extract_function_calls

if TYPE_CHECKING:
    from .dax_api_client import DaxApiClient


@dataclass
class ConversionContext:
    """Context for expression conversion."""
    table_name: str
    column_mappings: dict[str, str] = field(default_factory=dict)
    object_mappings: dict[str, str] = field(default_factory=dict)
    object_type: str = "measure"  # 'measure', 'column', 'filter'


class ExpressionConverter:
    """
    Converts SAP BO expressions to DAX.

    Handles:
    - @Select references
    - @Where clauses
    - @Prompt parameters
    - Function calls
    - Operators
    - Column references
    """

    # SAP BO special syntax patterns
    SELECT_PATTERN = re.compile(
        r'@Select\s*\(\s*([^)]+)\s*\)',
        re.IGNORECASE
    )
    WHERE_PATTERN = re.compile(
        r'@Where\s*\(\s*([^)]+)\s*\)',
        re.IGNORECASE
    )
    PROMPT_PATTERN = re.compile(
        r"@Prompt\s*\(\s*'([^']+)'\s*(?:,\s*'([^']+)')?\s*(?:,\s*'([^']+)')?\s*\)",
        re.IGNORECASE
    )
    VARIABLE_PATTERN = re.compile(
        r'@Variable\s*\(\s*[\'"]?(\w+)[\'"]?\s*\)',
        re.IGNORECASE
    )

    # Column reference patterns
    IDENTIFIER_PATTERN = r'(?:"[^"]+"|[\w$]+)'
    # 4-part: Database.Schema.Table.Column (SAP BO style)
    DB_SCHEMA_TABLE_COLUMN_PATTERN = re.compile(
        rf'({IDENTIFIER_PATTERN})\s*\.\s*({IDENTIFIER_PATTERN})\s*\.\s*({IDENTIFIER_PATTERN})\s*\.\s*({IDENTIFIER_PATTERN})'
    )
    # 3-part: Schema.Table.Column or Database.Table.Column
    SCHEMA_TABLE_COLUMN_PATTERN = re.compile(
        rf'({IDENTIFIER_PATTERN})\s*\.\s*({IDENTIFIER_PATTERN})\s*\.\s*({IDENTIFIER_PATTERN})'
    )
    # 2-part: Table.Column
    COLUMN_REF_PATTERN = re.compile(
        rf'({IDENTIFIER_PATTERN})\s*\.\s*({IDENTIFIER_PATTERN})'
    )

    # Operator mappings
    OPERATOR_MAP = {
        '<>': '!=',
        '=': '==',
        ' And ': ' && ',
        ' Or ': ' || ',
        ' Not ': ' NOT ',
        ' Mod ': ' % ',
    }

    def __init__(
        self,
        llm_client: Optional[object] = None,
        config: Optional[dict] = None,
        dax_api_client: Optional["DaxApiClient"] = None,
    ):
        """
        Initialize the expression converter.

        Args:
            llm_client: Optional LLM client for complex conversions
            config: Optional configuration dictionary
            dax_api_client: Optional DAX API client for AI-powered conversion
        """
        self.llm_client = llm_client
        self.config = config or {}
        self.function_mapper = FunctionMapper()
        self._conversion_cache: dict[str, str] = {}
        self._dax_api_client = dax_api_client
        self._use_dax_api = config.get("use_dax_api", False) if config else False

    def convert(
        self,
        expression: str,
        table_name: str,
        column_mappings: Optional[dict[str, str]] = None,
        object_mappings: Optional[dict[str, str]] = None,
        object_type: str = "measure",
    ) -> ConversionResult:
        """
        Convert a SAP BO expression to DAX.

        Args:
            expression: SAP BO expression string
            table_name: Target Power BI table name
            column_mappings: Map of BO column names to PBI column names
            object_mappings: Map of BO object names to PBI measure/column names
            object_type: Type of object ('measure', 'column', 'filter')

        Returns:
            ConversionResult with DAX expression and metadata
        """
        if not expression or not expression.strip():
            return ConversionResult(
                dax_expression="",
                confidence=1.0,
                original_expression=expression,
            )

        # Check cache
        cache_key = f"{expression}::{table_name}::{object_type}"
        if cache_key in self._conversion_cache:
            return ConversionResult(
                dax_expression=self._conversion_cache[cache_key],
                confidence=1.0,
                original_expression=expression,
            )

        # Try DAX API conversion first if enabled
        if self._use_dax_api and self._dax_api_client:
            api_result = self._convert_via_api(
                expression=expression,
                table_name=table_name,
                column_mappings=column_mappings,
                object_mappings=object_mappings,
                object_type=object_type,
            )
            if api_result and api_result.dax_expression:
                # Cache successful API conversion
                self._conversion_cache[cache_key] = api_result.dax_expression
                return api_result

        # Create conversion context
        context = ConversionContext(
            table_name=table_name,
            column_mappings=column_mappings or {},
            object_mappings=object_mappings or {},
            object_type=object_type,
        )

        warnings = []
        confidence = 1.0
        used_llm = False

        try:
            # Step 1: Handle @Select references
            dax_expr = self._convert_select_references(expression, context)

            # Step 2: Handle @Where clauses
            dax_expr, where_warnings = self._convert_where_clauses(dax_expr, context)
            warnings.extend(where_warnings)

            # Step 3: Handle @Prompt parameters
            dax_expr, prompt_warnings = self._convert_prompts(dax_expr, context)
            warnings.extend(prompt_warnings)

            # Step 4: Handle @Variable references
            dax_expr = self._convert_variables(dax_expr, context)

            # Step 5: Convert column references (Table.Column)
            dax_expr = self._convert_column_references(dax_expr, context)

            # Step 6: Convert function calls
            dax_expr, func_warnings = self._convert_functions(dax_expr, context)
            warnings.extend(func_warnings)

            # Step 7: Convert operators
            dax_expr = self._convert_operators(dax_expr)

            # Step 8: Clean up
            dax_expr = self._cleanup_expression(dax_expr)

            # Adjust confidence based on warnings
            if warnings:
                confidence = max(0.5, 1.0 - (len(warnings) * 0.1))

            # Cache successful conversion
            self._conversion_cache[cache_key] = dax_expr

            return ConversionResult(
                dax_expression=dax_expr,
                confidence=confidence,
                warnings=warnings,
                used_llm=used_llm,
                original_expression=expression,
            )

        except Exception as e:
            log_warning(f"Expression conversion failed: {e}")
            return ConversionResult(
                dax_expression=f"/* Conversion failed: {expression} */",
                confidence=0.0,
                warnings=[f"Conversion error: {str(e)}"],
                original_expression=expression,
            )

    def _convert_select_references(
        self,
        expression: str,
        context: ConversionContext,
    ) -> str:
        """
        Convert @Select(Class\Object) references to column/measure references.

        @Select(Sales\Revenue) -> [Revenue] or SUM(Table[Revenue])
        """
        def replace_select(match: re.Match) -> str:
            ref = match.group(1).strip()

            # Parse Class\Object format
            if '\\' in ref:
                parts = ref.split('\\')
                object_name = parts[-1].strip()
            else:
                object_name = ref.strip()

            # Check object mappings
            if object_name in context.object_mappings:
                return context.object_mappings[object_name]

            # Return as column reference
            return f"[{object_name}]"

        return self.SELECT_PATTERN.sub(replace_select, expression)

    def _convert_where_clauses(
        self,
        expression: str,
        context: ConversionContext,
    ) -> tuple[str, list[str]]:
        """
        Convert @Where clauses to CALCULATE filters.

        @Where(Year = 2024) -> CALCULATE(..., Year = 2024)
        """
        warnings = []

        matches = list(self.WHERE_PATTERN.finditer(expression))
        if not matches:
            return expression, warnings

        # Extract where conditions
        conditions = []
        for match in matches:
            condition = match.group(1).strip()
            conditions.append(condition)

        # Remove @Where from expression
        expr_without_where = self.WHERE_PATTERN.sub('', expression).strip()

        if conditions:
            # Wrap in CALCULATE with filters
            filter_expr = ', '.join(conditions)
            result = f"CALCULATE({expr_without_where}, {filter_expr})"
            warnings.append("@Where clause converted to CALCULATE - verify filter syntax")
            return result, warnings

        return expression, warnings

    def _convert_prompts(
        self,
        expression: str,
        context: ConversionContext,
    ) -> tuple[str, list[str]]:
        """
        Convert @Prompt to parameter references.

        @Prompt('Enter Year','N') -> SELECTEDVALUE(Parameter[Value])
        """
        warnings = []

        def replace_prompt(match: re.Match) -> str:
            prompt_name = match.group(1)
            table_name = parameter_table_name(prompt_name)
            warnings.append(
                f"@Prompt('{prompt_name}') converted to parameter reference - "
                "query parameter artifacts should be generated in Power BI"
            )
            return f"SELECTEDVALUE({table_name}[Value])"

        result = self.PROMPT_PATTERN.sub(replace_prompt, expression)
        return result, warnings

    def _convert_variables(
        self,
        expression: str,
        context: ConversionContext,
    ) -> str:
        """
        Convert @Variable references.

        @Variable('VAR_NAME') -> [VAR_NAME]
        """
        def replace_variable(match: re.Match) -> str:
            var_name = match.group(1)
            return f"[{var_name}]"

        return self.VARIABLE_PATTERN.sub(replace_variable, expression)

    def _convert_column_references(
        self,
        expression: str,
        context: ConversionContext,
    ) -> str:
        """
        Convert column references to Power BI format.

        Handles multiple patterns:
        - Database.Schema.Table.Column -> Table[Column]
        - Schema.Table.Column -> Table[Column]
        - Table.Column -> Table[Column]
        """
        result = expression

        def clean_identifier(value: str) -> str:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] == '"':
                return value[1:-1]
            return value

        # First, handle 4-part references: Database.Schema.Table.Column
        def replace_4part_ref(match: re.Match) -> str:
            database = clean_identifier(match.group(1))
            schema = clean_identifier(match.group(2))
            table = clean_identifier(match.group(3))
            column = clean_identifier(match.group(4))

            # Check column mappings first
            full_ref = f"{database}.{schema}.{table}.{column}"
            if full_ref in context.column_mappings:
                return context.column_mappings[full_ref]

            # Use the table name and column for Power BI format
            return f"{table}[{column}]"

        result = self.DB_SCHEMA_TABLE_COLUMN_PATTERN.sub(replace_4part_ref, result)

        # Then, handle 3-part references: Schema.Table.Column
        def replace_3part_ref(match: re.Match) -> str:
            schema = clean_identifier(match.group(1))
            table = clean_identifier(match.group(2))
            column = clean_identifier(match.group(3))

            # Check if first part is a known function (don't convert)
            if self.function_mapper.is_known_function(schema):
                return match.group(0)

            # Check column mappings
            full_ref = f"{schema}.{table}.{column}"
            if full_ref in context.column_mappings:
                return context.column_mappings[full_ref]

            # Use the table name and column for Power BI format
            return f"{table}[{column}]"

        result = self.SCHEMA_TABLE_COLUMN_PATTERN.sub(replace_3part_ref, result)

        # Finally, handle 2-part references: Table.Column
        def replace_2part_ref(match: re.Match) -> str:
            table = clean_identifier(match.group(1))
            column = clean_identifier(match.group(2))

            # Check if it's a known function (don't convert)
            if self.function_mapper.is_known_function(table):
                return match.group(0)

            # Check column mappings
            full_ref = f"{table}.{column}"
            if full_ref in context.column_mappings:
                return context.column_mappings[full_ref]

            # Convert to Power BI format
            return f"{table}[{column}]"

        result = self.COLUMN_REF_PATTERN.sub(replace_2part_ref, result)

        return result

    def _convert_functions(
        self,
        expression: str,
        context: ConversionContext,
    ) -> tuple[str, list[str]]:
        """
        Convert SAP BO functions to DAX functions.
        """
        warnings = []
        result = expression

        # Extract and convert function calls
        functions = extract_function_calls(expression)

        for func_name, args in functions:
            if not self.function_mapper.is_known_function(func_name):
                warnings.append(f"Unknown function: {func_name}")
                continue

            # Build original function call pattern
            # This is simplified - in production would need more robust matching
            old_call = f"{func_name}({', '.join(args)})"

            # Get DAX equivalent
            new_call = self.function_mapper.map_function(
                func_name, args, context.table_name
            )

            # Replace in expression (case-insensitive)
            result = re.sub(
                rf'@?{re.escape(old_call)}',
                new_call,
                result,
                flags=re.IGNORECASE
            )

        return result, warnings

    def _convert_operators(self, expression: str) -> str:
        """Convert SAP BO operators to DAX operators."""
        result = expression

        for bo_op, dax_op in self.OPERATOR_MAP.items():
            result = re.sub(
                re.escape(bo_op),
                dax_op,
                result,
                flags=re.IGNORECASE
            )

        return result

    def _cleanup_expression(self, expression: str) -> str:
        """Clean up the converted expression."""
        # Remove extra whitespace
        result = re.sub(r'\s+', ' ', expression)
        result = result.strip()

        # Fix double operators
        result = re.sub(r'==\s*==', '==', result)

        # Ensure proper DAX syntax for comparisons in filters
        # (DAX uses = not == for comparisons)
        # This is context-dependent, so we leave == for now

        return result

    def convert_simple_column_reference(
        self,
        column_name: str,
        table_name: str,
    ) -> str:
        """
        Convert a simple column reference to DAX format.

        Args:
            column_name: Column name
            table_name: Table name

        Returns:
            DAX column reference: Table[Column]
        """
        return f"{table_name}[{column_name}]"

    def convert_aggregation(
        self,
        column_ref: str,
        aggregation_type: str,
    ) -> str:
        """
        Wrap a column reference in an aggregation function.

        Args:
            column_ref: DAX column reference (Table[Column])
            aggregation_type: Aggregation type (sum, count, average, etc.)

        Returns:
            DAX aggregation expression
        """
        agg_map = {
            'sum': 'SUM',
            'count': 'COUNT',
            'countdistinct': 'DISTINCTCOUNT',
            'distinctcount': 'DISTINCTCOUNT',
            'average': 'AVERAGE',
            'avg': 'AVERAGE',
            'min': 'MIN',
            'max': 'MAX',
        }

        dax_func = agg_map.get(aggregation_type.lower(), 'SUM')
        return f"{dax_func}({column_ref})"

    def _convert_via_api(
        self,
        expression: str,
        table_name: str,
        column_mappings: Optional[dict[str, str]] = None,
        object_mappings: Optional[dict[str, str]] = None,
        object_type: str = "measure",
    ) -> Optional[ConversionResult]:
        """
        Convert expression using the DAX API service.

        Args:
            expression: SAP BO expression to convert
            table_name: Target Power BI table name
            column_mappings: Column name mappings
            object_mappings: Object name mappings
            object_type: Type of object being converted

        Returns:
            ConversionResult if successful, None otherwise
        """
        if not self._dax_api_client:
            return None

        try:
            # Check API availability
            if not self._dax_api_client.is_available:
                log_debug("DAX API not available, falling back to rule-based conversion")
                return None

            log_debug(f"Converting via DAX API: {expression[:50]}...")

            # Call appropriate API method based on object type
            if object_type == "measure":
                response = self._dax_api_client.convert_measure(
                    measure_name="",  # Name not needed for expression conversion
                    expression=expression,
                    table_name=table_name,
                    column_mappings=column_mappings,
                    object_mappings=object_mappings,
                )
            elif object_type == "column":
                response = self._dax_api_client.convert_dimension(
                    dimension_name="",
                    expression=expression,
                    table_name=table_name,
                    column_mappings=column_mappings,
                )
            else:
                response = self._dax_api_client.convert_expression(
                    expression=expression,
                    expression_type=object_type,
                    table_name=table_name,
                    column_mappings=column_mappings,
                    object_mappings=object_mappings,
                )

            if response.success and response.dax_expression:
                log_info(f"DAX API conversion successful (confidence: {response.confidence})")
                return ConversionResult(
                    dax_expression=response.dax_expression,
                    confidence=response.confidence,
                    warnings=response.warnings or [],
                    used_llm=response.used_llm,
                    used_api=True,
                    original_expression=expression,
                )
            else:
                log_debug(f"DAX API conversion failed: {response.error}")
                return None

        except Exception as e:
            log_warning(f"DAX API conversion error: {e}")
            return None

    def set_dax_api_client(self, client: "DaxApiClient", enable: bool = True) -> None:
        """
        Set or update the DAX API client.

        Args:
            client: DaxApiClient instance
            enable: Whether to enable API-based conversion
        """
        self._dax_api_client = client
        self._use_dax_api = enable
