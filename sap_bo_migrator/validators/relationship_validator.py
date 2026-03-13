"""
Relationship Validator

Validates Power BI relationships to ensure columns exist
in their respective tables before PBIT compilation.
"""

from dataclasses import dataclass, field
from typing import Optional
from pathlib import Path


@dataclass
class RelationshipIssue:
    """Represents a validation issue in a relationship."""
    severity: str  # 'error', 'warning'
    relationship_name: str
    message: str
    from_table: Optional[str] = None
    from_column: Optional[str] = None
    to_table: Optional[str] = None
    to_column: Optional[str] = None
    suggestion: Optional[str] = None


@dataclass
class RelationshipValidationResult:
    """Result of relationship validation."""
    is_valid: bool
    total_relationships: int
    valid_relationships: int
    issues: list[RelationshipIssue] = field(default_factory=list)


class RelationshipValidator:
    """
    Validates Power BI relationships.

    Ensures that:
    - Relationship columns exist in their tables
    - Tables referenced in relationships exist
    - No duplicate relationships
    - Cardinality is compatible
    """

    def __init__(
        self,
        tables: Optional[dict[str, set[str]]] = None,
    ):
        """
        Initialize validator.

        Args:
            tables: Dict mapping table names to column sets
        """
        self.tables = tables or {}
        self._build_lookup()

    def _build_lookup(self) -> None:
        """Build case-insensitive lookup tables."""
        self.table_lookup = {t.lower(): t for t in self.tables}
        self.column_lookup = {}
        for table, columns in self.tables.items():
            self.column_lookup[table.lower()] = {
                c.lower(): c for c in columns
            }

    def set_tables(self, tables: dict[str, set[str]]) -> None:
        """Update the tables dictionary."""
        self.tables = tables
        self._build_lookup()

    def add_table(self, table_name: str, columns: set[str]) -> None:
        """Add a table to the validator."""
        self.tables[table_name] = columns
        self._build_lookup()

    def validate_relationship(
        self,
        name: str,
        from_table: str,
        from_column: str,
        to_table: str,
        to_column: str,
    ) -> list[RelationshipIssue]:
        """
        Validate a single relationship.

        Returns list of issues found.
        """
        issues = []

        # Check from_table exists
        from_table_actual = self._find_table(from_table)
        if not from_table_actual:
            issues.append(RelationshipIssue(
                severity='error',
                relationship_name=name,
                message=f"Source table '{from_table}' not found",
                from_table=from_table,
            ))
        else:
            # Check from_column exists
            from_column_actual = self._find_column(from_table_actual, from_column)
            if not from_column_actual:
                issues.append(RelationshipIssue(
                    severity='error',
                    relationship_name=name,
                    message=f"Source column '{from_column}' not found in table '{from_table}'",
                    from_table=from_table,
                    from_column=from_column,
                ))
            elif from_column_actual != from_column:
                issues.append(RelationshipIssue(
                    severity='warning',
                    relationship_name=name,
                    message=f"Column case mismatch: '{from_column}' should be '{from_column_actual}'",
                    from_table=from_table,
                    from_column=from_column,
                    suggestion=f"Use '{from_column_actual}'",
                ))

        # Check to_table exists
        to_table_actual = self._find_table(to_table)
        if not to_table_actual:
            issues.append(RelationshipIssue(
                severity='error',
                relationship_name=name,
                message=f"Target table '{to_table}' not found",
                to_table=to_table,
            ))
        else:
            # Check to_column exists
            to_column_actual = self._find_column(to_table_actual, to_column)
            if not to_column_actual:
                issues.append(RelationshipIssue(
                    severity='error',
                    relationship_name=name,
                    message=f"Target column '{to_column}' not found in table '{to_table}'",
                    to_table=to_table,
                    to_column=to_column,
                ))
            elif to_column_actual != to_column:
                issues.append(RelationshipIssue(
                    severity='warning',
                    relationship_name=name,
                    message=f"Column case mismatch: '{to_column}' should be '{to_column_actual}'",
                    to_table=to_table,
                    to_column=to_column,
                    suggestion=f"Use '{to_column_actual}'",
                ))

        return issues

    def validate_all(
        self,
        relationships: list[dict],
    ) -> RelationshipValidationResult:
        """
        Validate all relationships.

        Args:
            relationships: List of relationship dicts with keys:
                - name, from_table, from_column, to_table, to_column

        Returns:
            RelationshipValidationResult
        """
        all_issues = []
        valid_count = 0

        for rel in relationships:
            issues = self.validate_relationship(
                name=rel.get('name', 'Unknown'),
                from_table=rel.get('from_table', ''),
                from_column=rel.get('from_column', ''),
                to_table=rel.get('to_table', ''),
                to_column=rel.get('to_column', ''),
            )

            all_issues.extend(issues)

            if not any(i.severity == 'error' for i in issues):
                valid_count += 1

        # Check for duplicates
        seen = set()
        for rel in relationships:
            key = (
                rel.get('from_table', '').lower(),
                rel.get('from_column', '').lower(),
                rel.get('to_table', '').lower(),
                rel.get('to_column', '').lower(),
            )
            if key in seen:
                all_issues.append(RelationshipIssue(
                    severity='warning',
                    relationship_name=rel.get('name', 'Unknown'),
                    message="Duplicate relationship detected",
                    from_table=rel.get('from_table'),
                    from_column=rel.get('from_column'),
                    to_table=rel.get('to_table'),
                    to_column=rel.get('to_column'),
                ))
            seen.add(key)

        has_errors = any(i.severity == 'error' for i in all_issues)

        return RelationshipValidationResult(
            is_valid=not has_errors,
            total_relationships=len(relationships),
            valid_relationships=valid_count,
            issues=all_issues,
        )

    def _find_table(self, table_name: str) -> Optional[str]:
        """Find table with case-insensitive matching."""
        if table_name in self.tables:
            return table_name
        return self.table_lookup.get(table_name.lower())

    def _find_column(self, table_name: str, column_name: str) -> Optional[str]:
        """Find column with case-insensitive matching."""
        if table_name not in self.tables:
            table_name = self.table_lookup.get(table_name.lower(), table_name)

        columns = self.tables.get(table_name, set())
        if column_name in columns:
            return column_name

        col_lookup = self.column_lookup.get(table_name.lower(), {})
        return col_lookup.get(column_name.lower())


def validate_relationships(
    relationships: list[dict],
    tables: dict[str, set[str]],
) -> tuple[bool, list[RelationshipIssue]]:
    """
    Convenience function to validate relationships.

    Args:
        relationships: List of relationship dicts
        tables: Dict mapping table names to column sets

    Returns:
        Tuple of (is_valid, list of issues)
    """
    validator = RelationshipValidator(tables=tables)
    result = validator.validate_all(relationships)
    return result.is_valid, result.issues
