"""
Helpers for classifying SAP BO business object expressions.
"""

from __future__ import annotations

import re


_IDENTIFIER = r'(?:"[^"]+"|[\w$]+)'
_SIMPLE_REFERENCE_PATTERN = re.compile(
    rf'^{_IDENTIFIER}(?:\s*\.\s*{_IDENTIFIER}){{1,3}}$'
)
_SELECT_REFERENCE_PATTERN = re.compile(
    r'@Select\s*\(\s*([^)]+?)\s*\)',
    re.IGNORECASE,
)
_AGGREGATE_AWARE_PATTERN = re.compile(
    r'^@aggregate_aware\s*\((.*)\)$',
    re.IGNORECASE | re.DOTALL,
)
_FUNCTION_PATTERNS = [
    r'\bSUM\s*\(',
    r'\bCOUNT\s*\(',
    r'\bAVG\s*\(',
    r'\bAVERAGE\s*\(',
    r'\bMIN\s*\(',
    r'\bMAX\s*\(',
    r'\bMEDIAN\s*\(',
    r'\bSTDEV(?:P)?\s*\(',
    r'\bVAR(?:P)?\s*\(',
    r'\bCASE\b',
    r'\bWHEN\b',
    r'\bIF\s*\(',
    r'\bIIF\s*\(',
    r'\bCOALESCE\s*\(',
    r'\bNULLIF\s*\(',
    r'\bNVL\s*\(',
    r'\bCONCAT(?:ENATE)?\s*\(',
    r'\bLEFT\s*\(',
    r'\bRIGHT\s*\(',
    r'\bSUBSTR(?:ING)?\s*\(',
    r'\bUPPER\s*\(',
    r'\bLOWER\s*\(',
    r'\bTRIM\s*\(',
    r'\bROUND\s*\(',
    r'\bABS\s*\(',
    r'\bFLOOR\s*\(',
    r'\bCEIL(?:ING)?\s*\(',
    r'\bYEAR\s*\(',
    r'\bMONTH\s*\(',
    r'\bDAY\s*\(',
    r'\bFORMAT\s*\(',
    r'\bDATEDIFF\s*\(',
    r'\bCAST\s*\(',
    r'\bCONVERT\s*\(',
    r'\{fn\s+\w+\s*\(',
]
_MEASURE_SEED_PATTERNS = [
    'SUM(',
    'COUNT(',
    'AVG(',
    'AVERAGE(',
    'MIN(',
    'MAX(',
    'MEDIAN(',
    'STDEV(',
    'VAR(',
    '@PROMPT',
    '@VARIABLE',
]


def split_top_level_arguments(value: str) -> list[str]:
    """Split a function argument list without breaking nested expressions."""
    if not value:
        return []

    args: list[str] = []
    current: list[str] = []
    depth = 0
    in_single_quote = False
    in_double_quote = False

    for char in value:
        if char == "'" and not in_double_quote:
            in_single_quote = not in_single_quote
        elif char == '"' and not in_single_quote:
            in_double_quote = not in_double_quote
        elif not in_single_quote and not in_double_quote:
            if char == '(':
                depth += 1
            elif char == ')':
                depth = max(depth - 1, 0)
            elif char == ',' and depth == 0:
                args.append(''.join(current).strip())
                current = []
                continue

        current.append(char)

    if current:
        args.append(''.join(current).strip())

    return [arg for arg in args if arg]


def strip_quotes(identifier: str) -> str:
    """Remove identifier quotes used in SQL/SAP BO expressions."""
    value = identifier.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return value[1:-1]
    return value


def is_simple_reference(expression: str) -> bool:
    """Return True when the expression is only a dotted identifier path."""
    if not expression or not expression.strip():
        return False
    normalized = re.sub(r'\s+', '', expression.strip())
    return bool(_SIMPLE_REFERENCE_PATTERN.match(normalized))


def is_actual_calculation(expression: str) -> bool:
    """
    Determine whether an expression is a real calculation rather than a semantic alias.
    """
    if not expression or not expression.strip():
        return False

    expr = expression.strip()
    expr_upper = expr.upper()

    if is_simple_reference(expr):
        return False

    aggregate_aware_match = _AGGREGATE_AWARE_PATTERN.match(expr)
    if aggregate_aware_match:
        args = split_top_level_arguments(aggregate_aware_match.group(1))
        if not args:
            return False
        return any(is_actual_calculation(arg) for arg in args)

    if (
        '@SELECT' in expr_upper
        or '@WHERE' in expr_upper
        or '@PROMPT' in expr_upper
        or '@VARIABLE' in expr_upper
    ):
        return True

    for pattern in _FUNCTION_PATTERNS:
        if re.search(pattern, expr, re.IGNORECASE):
            return True

    if re.search(r'<>|!=|>=|<=', expr):
        return True

    if re.search(r'(?<![<>=!])=(?!=)', expr):
        return True

    if re.search(r'(?<![\w.])[-+*/](?![\w.])', expr):
        return True

    if re.search(r'\bAND\b|\bOR\b|\bNOT\b', expr_upper):
        return True

    return False


def is_measure_seed(
    expression: str,
    object_type: str | None = None,
    aggregation: str | None = None,
) -> bool:
    """Return True when the expression must be modeled as a measure."""
    object_type_lower = (object_type or '').lower()
    if object_type_lower in {'measure', 'indicator'}:
        return True

    aggregation_lower = (aggregation or '').strip().lower()
    if aggregation_lower and aggregation_lower not in {'none', 'detail'}:
        return True

    expr_upper = (expression or '').upper()
    return any(pattern in expr_upper for pattern in _MEASURE_SEED_PATTERNS)


def extract_select_references(expression: str) -> list[str]:
    """Extract referenced object names from @Select(...) calls."""
    references: list[str] = []
    for match in _SELECT_REFERENCE_PATTERN.finditer(expression or ''):
        ref = match.group(1).strip().strip("'\"")
        if '\\' in ref:
            ref = ref.split('\\')[-1].strip()
        references.append(ref)
    return references
