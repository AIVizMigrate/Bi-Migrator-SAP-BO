"""
TMDL Structure Validator

Validates TMDL output structure and content before compilation.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class TmdlIssue:
    """Represents a validation issue in TMDL."""
    severity: str  # 'error', 'warning', 'info'
    file_path: str
    message: str
    line_number: Optional[int] = None
    suggestion: Optional[str] = None


@dataclass
class TmdlValidationResult:
    """Result of TMDL validation."""
    is_valid: bool
    files_checked: int
    issues: list[TmdlIssue] = field(default_factory=list)
    tables_found: list[str] = field(default_factory=list)
    measures_found: list[str] = field(default_factory=list)
    relationships_found: int = 0


class TmdlValidator:
    """
    Validates TMDL file structure and content.

    Checks:
    - Required files exist (model.tmdl, database.tmdl)
    - TMDL syntax is valid
    - Table definitions are complete
    - Measure expressions are present
    - Relationship definitions are valid
    """

    REQUIRED_FILES = ['model.tmdl']
    OPTIONAL_FILES = ['database.tmdl', 'relationships.tmdl']

    # TMDL patterns
    TABLE_PATTERN = re.compile(r"^[ \t]*table\s+(?:'([^']+)'|([^\s]+))", re.MULTILINE)
    COLUMN_PATTERN = re.compile(r"^[ \t]+column\s+(?:'([^']+)'|([^\s]+))", re.MULTILINE)
    MEASURE_PATTERN = re.compile(r"^[ \t]+measure\s+(?:'([^']+)'|([^\s=]+))", re.MULTILINE)
    RELATIONSHIP_PATTERN = re.compile(r"^relationship\s+(\w+)", re.MULTILINE)

    def __init__(self):
        self.issues: list[TmdlIssue] = []

    def validate(self, project_dir: Path) -> TmdlValidationResult:
        """
        Validate TMDL project structure.

        Args:
            project_dir: Directory containing TMDL files

        Returns:
            TmdlValidationResult
        """
        self.issues = []
        tables_found = []
        measures_found = []
        relationships_found = 0
        files_checked = 0

        # Find definition directory
        definition_dir = project_dir / "definition"
        if not definition_dir.exists():
            definition_dir = project_dir

        # Check required files
        for req_file in self.REQUIRED_FILES:
            file_path = definition_dir / req_file
            if not file_path.exists():
                self.issues.append(TmdlIssue(
                    severity='error',
                    file_path=req_file,
                    message=f"Required file not found: {req_file}",
                ))
            else:
                files_checked += 1
                self._validate_tmdl_file(file_path)

        # Check tables directory
        tables_dir = definition_dir / "tables"
        if tables_dir.exists():
            for table_file in tables_dir.glob("*.tmdl"):
                files_checked += 1
                content = table_file.read_text(encoding='utf-8')

                # Extract table name
                table_match = self.TABLE_PATTERN.search(content)
                if table_match:
                    tables_found.append(self._extract_name(table_match))

                # Extract measures
                for measure_match in self.MEASURE_PATTERN.finditer(content):
                    measures_found.append(self._extract_name(measure_match))

                # Validate table file
                self._validate_table_file(table_file, content)
        else:
            self.issues.append(TmdlIssue(
                severity='warning',
                file_path='tables/',
                message="No tables directory found",
            ))

        # Check relationships file
        rel_file = definition_dir / "relationships.tmdl"
        if rel_file.exists():
            files_checked += 1
            content = rel_file.read_text(encoding='utf-8')
            relationships_found = len(self.RELATIONSHIP_PATTERN.findall(content))
            self._validate_relationships_file(rel_file, content)

        # Determine validity
        has_errors = any(i.severity == 'error' for i in self.issues)

        return TmdlValidationResult(
            is_valid=not has_errors,
            files_checked=files_checked,
            issues=self.issues,
            tables_found=tables_found,
            measures_found=measures_found,
            relationships_found=relationships_found,
        )

    def _validate_tmdl_file(self, file_path: Path) -> None:
        """Validate basic TMDL file syntax."""
        try:
            content = file_path.read_text(encoding='utf-8')

            # Check for empty file
            if not content.strip():
                self.issues.append(TmdlIssue(
                    severity='error',
                    file_path=str(file_path.name),
                    message="File is empty",
                ))
                return

            # Check for unclosed strings
            if content.count('```') % 2 != 0:
                self.issues.append(TmdlIssue(
                    severity='error',
                    file_path=str(file_path.name),
                    message="Unclosed triple-quote string",
                ))

        except UnicodeDecodeError as e:
            self.issues.append(TmdlIssue(
                severity='error',
                file_path=str(file_path.name),
                message=f"Encoding error: {e}",
            ))
        except Exception as e:
            self.issues.append(TmdlIssue(
                severity='error',
                file_path=str(file_path.name),
                message=f"Read error: {e}",
            ))

    def _validate_table_file(self, file_path: Path, content: str) -> None:
        """Validate table TMDL file."""
        # Check for table declaration
        if not self.TABLE_PATTERN.search(content):
            self.issues.append(TmdlIssue(
                severity='error',
                file_path=str(file_path.name),
                message="No table declaration found",
            ))
            return

        # Check for at least one column (unless it's a measures-only table)
        has_columns = bool(self.COLUMN_PATTERN.search(content))
        has_measures = bool(self.MEASURE_PATTERN.search(content))

        if not has_columns and not has_measures:
            self.issues.append(TmdlIssue(
                severity='warning',
                file_path=str(file_path.name),
                message="Table has no columns or measures",
            ))

        # Check measure expressions
        for match in self.MEASURE_PATTERN.finditer(content):
            measure_name = self._extract_name(match)
            line_end = content.find('\n', match.start())
            measure_line = content[match.start(): line_end if line_end != -1 else None]
            measure_pos = match.end()
            remaining = content[measure_pos:measure_pos + 500]

            has_expression = '=' in measure_line or 'expression:' in remaining.split('\n\n')[0]
            if not has_expression:
                self.issues.append(TmdlIssue(
                    severity='warning',
                    file_path=str(file_path.name),
                    message=f"Measure '{measure_name}' may be missing expression",
                ))

    @staticmethod
    def _extract_name(match: re.Match) -> str:
        """Extract the quoted or unquoted object name from a regex match."""
        return (match.group(1) or match.group(2) or "").strip()

    def _validate_relationships_file(self, file_path: Path, content: str) -> None:
        """Validate relationships TMDL file."""
        # Check each relationship has required properties
        relationships = self.RELATIONSHIP_PATTERN.findall(content)

        for rel_name in relationships:
            # Find relationship block
            rel_start = content.find(f"relationship {rel_name}")
            if rel_start == -1:
                continue

            # Find end of relationship (next relationship or end of file)
            next_rel = content.find("relationship ", rel_start + 1)
            rel_block = content[rel_start:next_rel if next_rel != -1 else None]

            # Check required properties
            if 'fromColumn:' not in rel_block:
                self.issues.append(TmdlIssue(
                    severity='error',
                    file_path=str(file_path.name),
                    message=f"Relationship '{rel_name}' missing fromColumn",
                ))

            if 'toColumn:' not in rel_block:
                self.issues.append(TmdlIssue(
                    severity='error',
                    file_path=str(file_path.name),
                    message=f"Relationship '{rel_name}' missing toColumn",
                ))


def validate_tmdl_structure(project_dir: Path) -> tuple[bool, list[TmdlIssue]]:
    """
    Convenience function to validate TMDL structure.

    Args:
        project_dir: Directory containing TMDL files

    Returns:
        Tuple of (is_valid, list of issues)
    """
    validator = TmdlValidator()
    result = validator.validate(project_dir)
    return result.is_valid, result.issues


def validate_tmdl_directory(model_dir: Path) -> TmdlValidationResult:
    """Validate TMDL files in the provided model directory."""
    validator = TmdlValidator()
    return validator.validate(Path(model_dir))


def generate_tmdl_validation_report(
    result: TmdlValidationResult,
    output_path: Path,
) -> Path:
    """Generate a markdown report from TMDL validation results."""
    output_path = Path(output_path)
    error_count = sum(1 for issue in result.issues if issue.severity == "error")
    warning_count = sum(1 for issue in result.issues if issue.severity == "warning")

    lines = [
        "# TMDL Validation Report",
        "",
        f"**Files Checked:** {result.files_checked}",
        f"**Status:** {'VALID' if result.is_valid else 'ISSUES FOUND'}",
        f"**Tables Found:** {len(result.tables_found)}",
        f"**Measures Found:** {len(result.measures_found)}",
        f"**Relationships Found:** {result.relationships_found}",
        f"**Errors:** {error_count}",
        f"**Warnings:** {warning_count}",
        "",
    ]

    errors = [issue for issue in result.issues if issue.severity == "error"]
    if errors:
        lines.extend(["## Errors", ""])
        for index, issue in enumerate(errors, start=1):
            lines.append(f"### {index}. {issue.message}")
            lines.append(f"- **File:** `{issue.file_path}`")
            if issue.line_number:
                lines.append(f"- **Line:** {issue.line_number}")
            if issue.suggestion:
                lines.append(f"- **Suggestion:** {issue.suggestion}")
            lines.append("")

    warnings = [issue for issue in result.issues if issue.severity == "warning"]
    if warnings:
        lines.extend(["## Warnings", ""])
        for index, issue in enumerate(warnings, start=1):
            lines.append(f"### {index}. {issue.message}")
            lines.append(f"- **File:** `{issue.file_path}`")
            if issue.line_number:
                lines.append(f"- **Line:** {issue.line_number}")
            if issue.suggestion:
                lines.append(f"- **Suggestion:** {issue.suggestion}")
            lines.append("")

    if result.is_valid and not result.issues:
        lines.extend([
            "## Summary",
            "",
            "All generated TMDL files passed structural validation.",
            "",
        ])

    output_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return output_path
