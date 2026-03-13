"""
DAX Expression Validator

Validates DAX expressions for syntax correctness and
table/column reference validity.
"""

import re
from dataclasses import dataclass, field
from typing import Optional
from pathlib import Path


@dataclass
class DaxReference:
    """Represents a table or column reference in DAX."""
    table_name: str
    column_name: Optional[str] = None
    original_text: str = ""
    line_number: int = 0

    @property
    def is_column_ref(self) -> bool:
        return self.column_name is not None

    def __str__(self) -> str:
        if self.column_name:
            return f"{self.table_name}[{self.column_name}]"
        return self.table_name


@dataclass
class DaxValidationIssue:
    """Represents a validation issue in DAX."""
    severity: str  # 'error', 'warning', 'info'
    message: str
    expression: str
    line_number: int = 0
    column_number: int = 0
    suggestion: Optional[str] = None


@dataclass
class DaxValidationResult:
    """Result of DAX validation."""
    is_valid: bool
    expression: str
    issues: list[DaxValidationIssue] = field(default_factory=list)
    references: list[DaxReference] = field(default_factory=list)
    auto_fixes_applied: list[str] = field(default_factory=list)


@dataclass
class DaxCalculationValidationResult:
    """Validation result for one migrated calculation."""
    calculation_name: str
    table_name: str
    formula_type: str
    expression: str
    is_valid: bool
    issues: list[DaxValidationIssue] = field(default_factory=list)
    error: Optional[str] = None


class DaxValidator:
    """
    Validates DAX expressions for correctness.

    Checks:
    - Syntax validity (balanced parentheses, quotes)
    - Table/column reference format
    - Known function usage
    - Reference resolution against known tables/columns
    """

    # DAX function patterns
    KNOWN_FUNCTIONS = {
        # Aggregation
        'SUM', 'COUNT', 'COUNTA', 'COUNTAX', 'COUNTX', 'COUNTROWS',
        'AVERAGE', 'AVERAGEX', 'MIN', 'MINX', 'MAX', 'MAXX',
        'DISTINCTCOUNT', 'DISTINCTCOUNTNOBLANK',
        # Logical
        'IF', 'AND', 'OR', 'NOT', 'SWITCH', 'TRUE', 'FALSE',
        'IFERROR', 'ISBLANK', 'ISERROR', 'ISLOGICAL', 'ISNUMBER', 'ISTEXT',
        # Text
        'CONCATENATE', 'CONCATENATEX', 'LEFT', 'RIGHT', 'MID', 'LEN',
        'UPPER', 'LOWER', 'TRIM', 'FORMAT', 'VALUE', 'SUBSTITUTE', 'FIND',
        # Date/Time
        'DATE', 'YEAR', 'MONTH', 'DAY', 'HOUR', 'MINUTE', 'SECOND',
        'TODAY', 'NOW', 'DATEDIFF', 'DATEADD', 'EOMONTH', 'WEEKDAY',
        'CALENDAR', 'CALENDARAUTO',
        # Filter
        'CALCULATE', 'CALCULATETABLE', 'FILTER', 'ALL', 'ALLEXCEPT',
        'ALLSELECTED', 'KEEPFILTERS', 'REMOVEFILTERS', 'VALUES', 'DISTINCT',
        'SELECTEDVALUE', 'HASONEVALUE', 'HASONEFILTER',
        # Table
        'SUMMARIZE', 'SUMMARIZECOLUMNS', 'ADDCOLUMNS', 'SELECTCOLUMNS',
        'UNION', 'INTERSECT', 'EXCEPT', 'CROSSJOIN', 'NATURALINNERJOIN',
        'NATURALLEFTOUTERJOIN', 'GENERATE', 'GENERATEALL', 'ROW',
        # Ranking
        'RANKX', 'TOPN', 'ROWNUMBER',
        # Math
        'ABS', 'CEILING', 'FLOOR', 'ROUND', 'ROUNDUP', 'ROUNDDOWN',
        'TRUNC', 'INT', 'MOD', 'POWER', 'SQRT', 'EXP', 'LN', 'LOG', 'LOG10',
        'SIGN', 'RAND', 'RANDBETWEEN',
        # Statistical
        'STDEV.P', 'STDEV.S', 'VAR.P', 'VAR.S', 'MEDIAN', 'PERCENTILE.INC',
        # Time Intelligence
        'TOTALYTD', 'TOTALQTD', 'TOTALMTD', 'SAMEPERIODLASTYEAR',
        'PREVIOUSMONTH', 'PREVIOUSQUARTER', 'PREVIOUSYEAR',
        'NEXTMONTH', 'NEXTQUARTER', 'NEXTYEAR', 'DATESBETWEEN',
        'DATESYTD', 'DATESQTD', 'DATESMTD', 'PARALLELPERIOD',
        # Relationship
        'RELATED', 'RELATEDTABLE', 'USERELATIONSHIP', 'CROSSFILTER',
        # Miscellaneous
        'BLANK', 'ERROR', 'DIVIDE', 'COALESCE', 'CONVERT',
    }

    # Pattern for table[column] references
    QUOTED_TABLE_COLUMN_PATTERN = re.compile(
        r"'([^']+)'\s*\[([^\]]+)\]"
    )
    BARE_TABLE_COLUMN_PATTERN = re.compile(
        r"(?<![\w'])\b([A-Za-z_][A-Za-z0-9_]*)\s*\[([^\]]+)\]"
    )

    # Pattern for [column] only references
    COLUMN_ONLY_PATTERN = re.compile(
        r"(?<![\w'])\[([^\]]+)\]"
    )

    def __init__(
        self,
        known_tables: Optional[set[str]] = None,
        known_columns: Optional[dict[str, set[str]]] = None,
        current_table: Optional[str] = None,
        auto_fix: bool = False,
    ):
        """
        Initialize validator.

        Args:
            known_tables: Set of valid table names
            known_columns: Dict mapping table names to column sets
            auto_fix: Whether to attempt automatic fixes
        """
        self.known_tables = known_tables or set()
        self.known_columns = known_columns or {}
        self.current_table = current_table
        self.auto_fix = auto_fix

    def validate(self, expression: str) -> DaxValidationResult:
        """
        Validate a DAX expression.

        Args:
            expression: DAX expression to validate

        Returns:
            DaxValidationResult with issues and references
        """
        issues = []
        references = []
        auto_fixes = []

        if not expression or not expression.strip():
            return DaxValidationResult(
                is_valid=True,
                expression=expression,
            )

        # Check syntax
        syntax_issues = self._check_syntax(expression)
        issues.extend(syntax_issues)

        # Extract and validate references
        refs = self._extract_references(expression)
        references.extend(refs)

        ref_issues = self._validate_references(refs)
        issues.extend(ref_issues)

        # Check function usage
        func_issues = self._check_functions(expression)
        issues.extend(func_issues)

        # Determine validity
        has_errors = any(i.severity == 'error' for i in issues)

        return DaxValidationResult(
            is_valid=not has_errors,
            expression=expression,
            issues=issues,
            references=references,
            auto_fixes_applied=auto_fixes,
        )

    def _check_syntax(self, expression: str) -> list[DaxValidationIssue]:
        """Check basic syntax validity."""
        issues = []

        # Check balanced parentheses
        paren_count = 0
        for i, char in enumerate(expression):
            if char == '(':
                paren_count += 1
            elif char == ')':
                paren_count -= 1
            if paren_count < 0:
                issues.append(DaxValidationIssue(
                    severity='error',
                    message="Unmatched closing parenthesis",
                    expression=expression,
                    column_number=i,
                ))
                break

        if paren_count > 0:
            issues.append(DaxValidationIssue(
                severity='error',
                message=f"Missing {paren_count} closing parenthesis(es)",
                expression=expression,
            ))

        # Check balanced brackets
        bracket_count = 0
        for i, char in enumerate(expression):
            if char == '[':
                bracket_count += 1
            elif char == ']':
                bracket_count -= 1
            if bracket_count < 0:
                issues.append(DaxValidationIssue(
                    severity='error',
                    message="Unmatched closing bracket",
                    expression=expression,
                    column_number=i,
                ))
                break

        if bracket_count > 0:
            issues.append(DaxValidationIssue(
                severity='error',
                message=f"Missing {bracket_count} closing bracket(s)",
                expression=expression,
            ))

        # Check balanced quotes
        in_string = False
        quote_char = None
        for i, char in enumerate(expression):
            if char in ('"', "'") and (i == 0 or expression[i-1] != '\\'):
                if not in_string:
                    in_string = True
                    quote_char = char
                elif char == quote_char:
                    in_string = False
                    quote_char = None

        if in_string:
            issues.append(DaxValidationIssue(
                severity='error',
                message="Unclosed string literal",
                expression=expression,
            ))

        return issues

    def _extract_references(self, expression: str) -> list[DaxReference]:
        """Extract table/column references from expression."""
        references = []

        # Find quoted 'Table'[Column] references
        for match in self.QUOTED_TABLE_COLUMN_PATTERN.finditer(expression):
            ref = DaxReference(
                table_name=match.group(1).strip(),
                column_name=match.group(2).strip(),
                original_text=match.group(0),
            )
            references.append(ref)

        # Find bare Table[Column] references
        for match in self.BARE_TABLE_COLUMN_PATTERN.finditer(expression):
            ref = DaxReference(
                table_name=match.group(1).strip(),
                column_name=match.group(2).strip(),
                original_text=match.group(0),
            )
            references.append(ref)

        # Find [Column] only references (measure references)
        for match in self.COLUMN_ONLY_PATTERN.finditer(expression):
            # Check if this is part of a Table[Column] reference
            start = match.start()
            if start > 0 and expression[start-1] not in ' ,(\t\n':
                continue

            ref = DaxReference(
                table_name="",
                column_name=match.group(1).strip(),
                original_text=match.group(0),
            )
            references.append(ref)

        return references

    def _validate_references(self, references: list[DaxReference]) -> list[DaxValidationIssue]:
        """Validate extracted references against known tables/columns."""
        issues = []

        for ref in references:
            # Skip if no known tables defined
            if not self.known_tables:
                continue

            if ref.table_name:
                # Check if table exists
                if ref.table_name not in self.known_tables:
                    # Try case-insensitive match
                    matched = False
                    for known_table in self.known_tables:
                        if known_table.lower() == ref.table_name.lower():
                            matched = True
                            issues.append(DaxValidationIssue(
                                severity='warning',
                                message=f"Table name case mismatch: '{ref.table_name}' should be '{known_table}'",
                                expression=ref.original_text,
                                suggestion=f"Use '{known_table}' instead",
                            ))
                            break

                    if not matched:
                        issues.append(DaxValidationIssue(
                            severity='error',
                            message=f"Unknown table: '{ref.table_name}'",
                            expression=ref.original_text,
                        ))
                    continue

                # Check if column exists in table
                if ref.column_name and ref.table_name in self.known_columns:
                    table_columns = self.known_columns[ref.table_name]
                    if ref.column_name not in table_columns:
                        # Try case-insensitive match
                        matched = False
                        for col in table_columns:
                            if col.lower() == ref.column_name.lower():
                                matched = True
                                issues.append(DaxValidationIssue(
                                    severity='warning',
                                    message=f"Column name case mismatch: '{ref.column_name}' should be '{col}'",
                                    expression=ref.original_text,
                                    suggestion=f"Use '{col}' instead",
                                ))
                                break

                        if not matched:
                            issues.append(DaxValidationIssue(
                                severity='error',
                                message=f"Unknown column '{ref.column_name}' in table '{ref.table_name}'",
                                expression=ref.original_text,
                            ))
            elif ref.column_name and self.current_table and self.current_table in self.known_columns:
                table_columns = self.known_columns[self.current_table]
                if ref.column_name not in table_columns:
                    matched = False
                    for col in table_columns:
                        if col.lower() == ref.column_name.lower():
                            matched = True
                            issues.append(DaxValidationIssue(
                                severity='warning',
                                message=(
                                    f"Column name case mismatch in table '{self.current_table}': "
                                    f"'{ref.column_name}' should be '{col}'"
                                ),
                                expression=ref.original_text,
                                suggestion=f"Use '{col}' instead",
                            ))
                            break

                    if not matched:
                        issues.append(DaxValidationIssue(
                            severity='error',
                            message=f"Unknown column '{ref.column_name}' in table '{self.current_table}'",
                            expression=ref.original_text,
                        ))

        return issues

    def _check_functions(self, expression: str) -> list[DaxValidationIssue]:
        """Check for unknown function usage."""
        issues = []

        # Find function calls: WORD(
        func_pattern = re.compile(r'\b([A-Za-z_][A-Za-z0-9_.]*)\s*\(')

        for match in func_pattern.finditer(expression):
            func_name = match.group(1).upper()

            # Skip if it looks like a table name
            if '[' in expression[match.end():match.end()+20]:
                continue

            if func_name not in self.KNOWN_FUNCTIONS:
                issues.append(DaxValidationIssue(
                    severity='warning',
                    message=f"Unknown or unsupported function: {func_name}",
                    expression=match.group(0),
                ))

        return issues


def validate_dax_expression(
    expression: str,
    known_tables: Optional[set[str]] = None,
    known_columns: Optional[dict[str, set[str]]] = None,
    current_table: Optional[str] = None,
) -> tuple[bool, list[DaxValidationIssue]]:
    """
    Convenience function to validate a DAX expression.

    Args:
        expression: DAX expression to validate
        known_tables: Optional set of valid table names
        known_columns: Optional dict of table -> columns

    Returns:
        Tuple of (is_valid, list of issues)
    """
    validator = DaxValidator(
        known_tables=known_tables,
        known_columns=known_columns,
        current_table=current_table,
    )
    result = validator.validate(expression)
    return result.is_valid, result.issues


def validate_dax_references(
    extracted_dir: Path,
    output_report: Optional[Path] = None,
) -> tuple[bool, list[DaxCalculationValidationResult], str]:
    """
    Validate migrated DAX expressions in an extracted directory.

    Mirrors Tableau's validator entry point so SAP BO test runs can produce the
    same style of artifact set.
    """
    extracted_dir = Path(extracted_dir)
    known_tables, known_columns = _load_known_tables_and_columns(extracted_dir)
    calculations_path = extracted_dir / "calculations.json"

    if not calculations_path.exists():
        raise FileNotFoundError(f"calculations.json not found: {calculations_path}")

    calculations = _load_calculations(calculations_path)
    results: list[DaxCalculationValidationResult] = []

    for calc in calculations:
        expression = calc.get("FormulaDax", "") or ""
        try:
            is_valid, issues = validate_dax_expression(
                expression,
                known_tables=known_tables,
                known_columns=known_columns,
                current_table=calc.get("TableName") or None,
            )
            results.append(
                DaxCalculationValidationResult(
                    calculation_name=calc.get("PowerBIName") or calc.get("FormulaCaptionBO") or "",
                    table_name=calc.get("TableName") or "",
                    formula_type=calc.get("FormulaTypeBO") or "",
                    expression=expression,
                    is_valid=is_valid,
                    issues=issues,
                )
            )
        except Exception as exc:
            results.append(
                DaxCalculationValidationResult(
                    calculation_name=calc.get("PowerBIName") or calc.get("FormulaCaptionBO") or "",
                    table_name=calc.get("TableName") or "",
                    formula_type=calc.get("FormulaTypeBO") or "",
                    expression=expression,
                    is_valid=False,
                    issues=[],
                    error=str(exc),
                )
            )

    if output_report is None:
        output_report = extracted_dir.parent / "DAX_VALIDATION_REPORT.md"

    report = generate_dax_validation_report(results, output_report)
    all_valid = all(result.is_valid and not result.error for result in results)
    return all_valid, results, report


def generate_dax_validation_report(
    results: list[DaxCalculationValidationResult],
    output_path: Path,
) -> str:
    """Write a markdown report for DAX validation results."""
    output_path = Path(output_path)
    valid_count = sum(1 for result in results if result.is_valid and not result.error)
    invalid_count = sum(1 for result in results if not result.is_valid and not result.error)
    error_count = sum(1 for result in results if result.error)

    lines = [
        "# DAX Validation Report",
        "",
        f"**Calculations Checked:** {len(results)}",
        f"**Valid:** {valid_count}",
        f"**Invalid:** {invalid_count}",
        f"**Errors:** {error_count}",
        f"**Status:** {'PASSED' if invalid_count == 0 and error_count == 0 else 'ISSUES FOUND'}",
        "",
    ]

    invalid_results = [result for result in results if not result.is_valid and not result.error]
    if invalid_results:
        lines.extend(["## Invalid References", ""])
        for index, result in enumerate(invalid_results, start=1):
            lines.append(f"### {index}. {result.calculation_name}")
            if result.table_name:
                lines.append(f"- **Table:** `{result.table_name}`")
            lines.append(f"- **Type:** {result.formula_type}")
            lines.append(f"- **Expression:** `{result.expression[:300]}`")
            for issue in result.issues:
                lines.append(f"- **{issue.severity.title()}:** {issue.message}")
            lines.append("")

    errored_results = [result for result in results if result.error]
    if errored_results:
        lines.extend(["## Validation Errors", ""])
        for index, result in enumerate(errored_results, start=1):
            lines.append(f"### {index}. {result.calculation_name}")
            lines.append(f"- **Error:** {result.error}")
            lines.append("")

    if not invalid_results and not errored_results:
        lines.extend([
            "## Summary",
            "",
            "All migrated DAX calculations passed basic syntax and reference validation.",
            "",
        ])

    report = "\n".join(lines).rstrip() + "\n"
    output_path.write_text(report, encoding="utf-8")
    return report


def _load_known_tables_and_columns(extracted_dir: Path) -> tuple[set[str], dict[str, set[str]]]:
    """Load known tables and columns from extracted table JSON files."""
    known_tables: set[str] = set()
    known_columns: dict[str, set[str]] = {}

    for table_file in extracted_dir.glob("table_*.json"):
        data = _load_json(table_file)
        table_name = data.get("source_name")
        if not table_name:
            continue
        known_tables.add(table_name)
        columns = {
            column.get("source_name") or column.get("name")
            for column in data.get("columns", [])
            if (column.get("source_name") or column.get("name"))
        }
        known_columns[table_name] = columns

    return known_tables, known_columns


def _load_calculations(calculations_path: Path) -> list[dict]:
    """Load calculations from calculations.json."""
    return _load_json(calculations_path).get("calculations", [])


def _load_json(path: Path) -> dict:
    """Load a JSON document from disk."""
    import json

    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)
