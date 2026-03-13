"""
Function Mapper for SAP BO to DAX conversion.

Maps SAP BO functions to their DAX equivalents.
"""

import re
from typing import Callable, Optional


class FunctionMapper:
    """
    Maps SAP BO functions to DAX equivalents.

    Handles both direct mappings and complex transformations.
    """

    # Direct function mappings (SAP BO function -> DAX function)
    DIRECT_MAPPINGS: dict[str, str] = {
        # Aggregation functions
        'sum': 'SUM',
        'count': 'COUNT',
        'avg': 'AVERAGE',
        'average': 'AVERAGE',
        'min': 'MIN',
        'max': 'MAX',
        'distinct': 'DISTINCTCOUNT',
        'countdistinct': 'DISTINCTCOUNT',

        # Date functions
        'year': 'YEAR',
        'month': 'MONTH',
        'day': 'DAY',
        'quarter': 'QUARTER',
        'week': 'WEEKNUM',
        'weekofyear': 'WEEKNUM',
        'dayofweek': 'WEEKDAY',
        'dayofyear': 'DAYOFYEAR',
        'currentdate': 'TODAY',
        'currentdatetime': 'NOW',
        'today': 'TODAY',
        'now': 'NOW',
        'dateadd': 'DATEADD',
        'datediff': 'DATEDIFF',

        # String functions
        'length': 'LEN',
        'len': 'LEN',
        'upper': 'UPPER',
        'lower': 'LOWER',
        'trim': 'TRIM',
        'ltrim': 'TRIM',  # DAX only has TRIM
        'rtrim': 'TRIM',
        'format': 'FORMAT',
        'cstr': 'FORMAT',
        'concatenate': 'CONCATENATE',
        'concat': 'CONCATENATE',
        'substr': 'MID',
        'substring': 'MID',
        'left': 'LEFT',
        'right': 'RIGHT',
        'replace': 'SUBSTITUTE',
        'pos': 'FIND',
        'instr': 'FIND',
        'charindex': 'FIND',

        # Numeric functions
        'abs': 'ABS',
        'ceiling': 'CEILING',
        'ceil': 'CEILING',
        'floor': 'FLOOR',
        'round': 'ROUND',
        'truncate': 'TRUNC',
        'trunc': 'TRUNC',
        'power': 'POWER',
        'sqrt': 'SQRT',
        'exp': 'EXP',
        'log': 'LOG',
        'log10': 'LOG10',
        'ln': 'LN',
        'mod': 'MOD',
        'sign': 'SIGN',
        'rand': 'RAND',
        'random': 'RAND',

        # Logical functions
        'if': 'IF',
        'iif': 'IF',
        'isnull': 'ISBLANK',
        'isnotnull': 'NOT(ISBLANK',  # Needs closing paren handling
        'coalesce': 'COALESCE',
        'nvl': 'COALESCE',
        'ifnull': 'COALESCE',
        'aggregate_aware': 'COALESCE',
        'aggregateaware': 'COALESCE',
        'nullif': 'IF',  # Needs transformation
        'case': 'SWITCH',

        # Conversion functions
        'tonumber': 'VALUE',
        'totext': 'FORMAT',
        'tostring': 'FORMAT',
        'todate': 'DATEVALUE',
        'cast': 'CONVERT',
        'convert': 'CONVERT',
    }

    # Complex mappings requiring custom transformation
    COMPLEX_MAPPINGS: dict[str, str] = {
        'runningsum': '_transform_running_sum',
        'runningcount': '_transform_running_count',
        'runningavg': '_transform_running_average',
        'runningaverage': '_transform_running_average',
        'rank': '_transform_rank',
        'previous': '_transform_previous',
        'next': '_transform_next',
        'percentage': '_transform_percentage',
        'percentoftotal': '_transform_percentage',
        'nofilter': '_transform_nofilter',
        'in': '_transform_in',
    }

    def __init__(self):
        """Initialize the function mapper."""
        self._cache: dict[str, str] = {}

    def map_function(
        self,
        func_name: str,
        args: list[str],
        table_context: Optional[str] = None,
    ) -> str:
        """
        Map a SAP BO function to DAX.

        Args:
            func_name: SAP BO function name
            args: Function arguments
            table_context: Optional table context for column references

        Returns:
            DAX function call as string
        """
        func_lower = func_name.lower()

        # Check for direct mapping
        if func_lower in self.DIRECT_MAPPINGS:
            dax_func = self.DIRECT_MAPPINGS[func_lower]

            # Special handling for functions that need adjustment
            if func_lower == 'isnotnull':
                # NOT(ISBLANK(arg))
                return f"NOT(ISBLANK({', '.join(args)}))"

            # Standard function call
            return f"{dax_func}({', '.join(args)})"

        # Check for complex mapping
        if func_lower in self.COMPLEX_MAPPINGS:
            transform_method = getattr(self, self.COMPLEX_MAPPINGS[func_lower])
            return transform_method(args, table_context)

        # Unknown function - return as-is with comment
        return f"/* SAP BO: {func_name} */ {func_name}({', '.join(args)})"

    def is_known_function(self, func_name: str) -> bool:
        """Check if a function has a known mapping."""
        func_lower = func_name.lower()
        return func_lower in self.DIRECT_MAPPINGS or func_lower in self.COMPLEX_MAPPINGS

    def get_dax_function(self, func_name: str) -> Optional[str]:
        """Get the DAX function name for a SAP BO function."""
        func_lower = func_name.lower()
        return self.DIRECT_MAPPINGS.get(func_lower)

    # ==========================================================================
    # Complex Transformation Methods
    # ==========================================================================

    def _transform_running_sum(
        self,
        args: list[str],
        table_context: Optional[str] = None,
    ) -> str:
        """
        Transform RunningSum to DAX.

        RunningSum(measure) -> CALCULATE(SUM(...), FILTER(ALL(...), ... <= MAX(...)))
        """
        if not args:
            return "/* RunningSum: missing argument */"

        measure = args[0]
        # Extract table and column if possible
        if table_context:
            return (
                f"CALCULATE("
                f"SUM({measure}), "
                f"FILTER(ALL({table_context}), {table_context}[Date] <= MAX({table_context}[Date]))"
                f")"
            )
        return f"/* RunningSum needs context */ CALCULATE(SUM({measure}), ...)"

    def _transform_running_count(
        self,
        args: list[str],
        table_context: Optional[str] = None,
    ) -> str:
        """Transform RunningCount to DAX."""
        if not args:
            return "/* RunningCount: missing argument */"

        measure = args[0]
        if table_context:
            return (
                f"CALCULATE("
                f"COUNT({measure}), "
                f"FILTER(ALL({table_context}), {table_context}[Date] <= MAX({table_context}[Date]))"
                f")"
            )
        return f"/* RunningCount needs context */ CALCULATE(COUNT({measure}), ...)"

    def _transform_running_average(
        self,
        args: list[str],
        table_context: Optional[str] = None,
    ) -> str:
        """Transform RunningAvg to DAX."""
        if not args:
            return "/* RunningAvg: missing argument */"

        measure = args[0]
        if table_context:
            return (
                f"CALCULATE("
                f"AVERAGE({measure}), "
                f"FILTER(ALL({table_context}), {table_context}[Date] <= MAX({table_context}[Date]))"
                f")"
            )
        return f"/* RunningAvg needs context */ CALCULATE(AVERAGE({measure}), ...)"

    def _transform_rank(
        self,
        args: list[str],
        table_context: Optional[str] = None,
    ) -> str:
        """
        Transform Rank to DAX RANKX.

        Rank(measure) -> RANKX(ALL(Table), measure)
        """
        if not args:
            return "/* Rank: missing argument */"

        measure = args[0]
        order = "DESC"  # Default to descending
        if len(args) > 1:
            order = "ASC" if 'asc' in args[1].lower() else "DESC"

        if table_context:
            return f"RANKX(ALL({table_context}), {measure}, , {order})"
        return f"/* Rank needs table context */ RANKX(ALL(...), {measure}, , {order})"

    def _transform_previous(
        self,
        args: list[str],
        table_context: Optional[str] = None,
    ) -> str:
        """
        Transform Previous to DAX time intelligence.

        Previous(measure) -> CALCULATE(measure, PREVIOUSMONTH(...))
        """
        if not args:
            return "/* Previous: missing argument */"

        measure = args[0]
        # Assume monthly by default
        return f"CALCULATE({measure}, PREVIOUSMONTH({table_context}[Date]))"

    def _transform_next(
        self,
        args: list[str],
        table_context: Optional[str] = None,
    ) -> str:
        """Transform Next to DAX."""
        if not args:
            return "/* Next: missing argument */"

        measure = args[0]
        return f"CALCULATE({measure}, NEXTMONTH({table_context}[Date]))"

    def _transform_percentage(
        self,
        args: list[str],
        table_context: Optional[str] = None,
    ) -> str:
        """
        Transform Percentage/PercentOfTotal to DAX.

        Percentage(measure) -> DIVIDE(measure, CALCULATE(measure, ALL(...)))
        """
        if not args:
            return "/* Percentage: missing argument */"

        measure = args[0]
        if table_context:
            return f"DIVIDE({measure}, CALCULATE({measure}, ALL({table_context})))"
        return f"/* Percentage needs context */ DIVIDE({measure}, CALCULATE({measure}, ALL(...)))"

    def _transform_nofilter(
        self,
        args: list[str],
        table_context: Optional[str] = None,
    ) -> str:
        """Transform NoFilter to DAX REMOVEFILTERS."""
        if not args:
            return "REMOVEFILTERS()"
        return f"REMOVEFILTERS({', '.join(args)})"

    def _transform_in(
        self,
        args: list[str],
        table_context: Optional[str] = None,
    ) -> str:
        """
        Transform IN operator to DAX.

        column IN (val1, val2) -> column IN {val1, val2}
        """
        if len(args) < 2:
            return "/* IN: missing arguments */"

        column = args[0]
        values = args[1:]
        return f"{column} IN {{{', '.join(values)}}}"


# =============================================================================
# Expression Pattern Matchers
# =============================================================================

def extract_function_calls(expression: str) -> list[tuple[str, list[str]]]:
    """
    Extract function calls from an expression.

    Args:
        expression: SAP BO expression string

    Returns:
        List of (function_name, arguments) tuples
    """
    functions = []

    # Pattern to match function calls: FunctionName(args)
    pattern = r'(\w+)\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)'

    for match in re.finditer(pattern, expression, re.IGNORECASE):
        func_name = match.group(1)
        args_str = match.group(2)

        # Split arguments (handling nested parentheses)
        args = _split_arguments(args_str)
        functions.append((func_name, args))

    return functions


def _split_arguments(args_str: str) -> list[str]:
    """
    Split function arguments, handling nested parentheses.

    Args:
        args_str: Arguments string

    Returns:
        List of argument strings
    """
    if not args_str.strip():
        return []

    args = []
    current = []
    depth = 0

    for char in args_str:
        if char == '(':
            depth += 1
            current.append(char)
        elif char == ')':
            depth -= 1
            current.append(char)
        elif char == ',' and depth == 0:
            args.append(''.join(current).strip())
            current = []
        else:
            current.append(char)

    if current:
        args.append(''.join(current).strip())

    return [arg for arg in args if arg]
