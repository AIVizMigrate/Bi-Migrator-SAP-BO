"""
Calculation reference resolver for SAP BO to Power BI migration.

This mirrors Tableau's calculation reference module so SAP BO calculation
analysis has the same explicit stage boundary.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from ..common.calculation_utils import extract_select_references, strip_quotes

logger = logging.getLogger(__name__)


_IDENTIFIER = r'(?:"[^"]+"|[\w$]+)'
_COMPOUND_REFERENCE_PATTERN = re.compile(
    rf"{_IDENTIFIER}(?:\s*\.\s*{_IDENTIFIER}){{1,3}}"
)
_PROMPT_PATTERN = re.compile(r"@(Prompt|Variable)\s*\(", re.IGNORECASE)


class ReferenceType(Enum):
    """Type of reference found in a SAP BO formula."""

    BASE_COLUMN = "base_column"
    CALCULATION = "calculation"
    PARAMETER = "parameter"
    UNKNOWN = "unknown"


@dataclass
class CalculationReference:
    """Represents a single reference found in a formula."""

    name: str
    ref_type: ReferenceType
    is_qualified: bool
    qualifier: Optional[str] = None


@dataclass
class CalculationMetadata:
    """Metadata about a SAP BO calculation extracted during analysis."""

    internal_name: str
    display_name: str
    formula: str
    datasource_name: str
    references: list[CalculationReference]
    is_measure: bool


def build_table_columns_map(tables) -> dict[str, set[str]]:
    """Build a table -> column set mapping from SAP BO or PBI tables."""
    mapping: dict[str, set[str]] = {}
    for table in tables or []:
        table_name = getattr(table, "name", None)
        if not table_name:
            continue
        columns = getattr(table, "columns", []) or []
        mapping[table_name] = {getattr(column, "name", "") for column in columns if getattr(column, "name", "")}
    return mapping


class CalculationReferenceResolver:
    """Resolves and categorizes references in SAP BO expressions."""

    def __init__(
        self,
        table_columns_map: dict[str, set[str]],
        all_calculation_names: set[str],
        parameter_names: set[str],
    ):
        self.table_columns_map = {name: set(cols) for name, cols in table_columns_map.items()}
        self._table_name_lookup = {name.casefold(): name for name in self.table_columns_map}
        self._table_columns_lookup = {
            name.casefold(): {column.casefold() for column in cols}
            for name, cols in self.table_columns_map.items()
        }
        self.all_calculation_names = {name.casefold(): name for name in all_calculation_names if name}
        self.parameter_names = {name.casefold(): name for name in parameter_names if name}
        self.all_base_columns = {
            column.casefold()
            for columns in self.table_columns_map.values()
            for column in columns
            if column
        }

        logger.info(
            "ReferenceResolver initialized: %s tables, %s calculations",
            len(self.table_columns_map),
            len(self.all_calculation_names),
        )

    def resolve_formula_references(self, formula: str) -> list[CalculationReference]:
        """Parse a SAP BO formula and resolve its references."""
        references: list[CalculationReference] = []
        seen: set[tuple[str, ReferenceType, Optional[str]]] = set()

        for match in _COMPOUND_REFERENCE_PATTERN.finditer(formula or ""):
            raw_ref = match.group(0)
            parts = [strip_quotes(part) for part in re.split(r"\s*\.\s*", raw_ref)]
            if len(parts) < 2:
                continue

            qualifier = self._canonical_table_name(parts[-2])
            ref_name = parts[-1]
            ref_type = self._determine_reference_type(ref_name, qualifier)
            key = (ref_name.casefold(), ref_type, qualifier.casefold() if qualifier else None)
            if key in seen:
                continue
            seen.add(key)
            references.append(
                CalculationReference(
                    name=ref_name,
                    ref_type=ref_type,
                    is_qualified=qualifier is not None,
                    qualifier=qualifier,
                )
            )

        for ref_name in extract_select_references(formula):
            key = (ref_name.casefold(), ReferenceType.CALCULATION, None)
            if key in seen:
                continue
            seen.add(key)
            references.append(
                CalculationReference(
                    name=ref_name,
                    ref_type=ReferenceType.CALCULATION,
                    is_qualified=False,
                    qualifier=None,
                )
            )

        if formula and _PROMPT_PATTERN.search(formula):
            references.append(
                CalculationReference(
                    name="prompt",
                    ref_type=ReferenceType.PARAMETER,
                    is_qualified=False,
                    qualifier=None,
                )
            )

        return references

    def _determine_reference_type(self, ref_name: str, qualifier: Optional[str]) -> ReferenceType:
        ref_key = ref_name.casefold()
        if ref_key in self.parameter_names:
            return ReferenceType.PARAMETER

        if ref_key in self.all_calculation_names:
            return ReferenceType.CALCULATION

        if qualifier:
            table_key = qualifier.casefold()
            if ref_key in self._table_columns_lookup.get(table_key, set()):
                return ReferenceType.BASE_COLUMN

        if ref_key in self.all_base_columns:
            return ReferenceType.BASE_COLUMN

        return ReferenceType.UNKNOWN

    def categorize_references(
        self,
        references: list[CalculationReference],
    ) -> tuple[set[str], set[str], set[str]]:
        """Split references into base columns, calculations, and parameters."""
        base_columns = set()
        calculations = set()
        parameters = set()

        for ref in references:
            if ref.ref_type == ReferenceType.BASE_COLUMN:
                base_columns.add(ref.name)
            elif ref.ref_type == ReferenceType.CALCULATION:
                calculations.add(ref.name)
            elif ref.ref_type == ReferenceType.PARAMETER:
                parameters.add(ref.name)
            else:
                base_columns.add(ref.name)

        return base_columns, calculations, parameters

    def can_assign_to_table(self, base_column_refs: set[str], table_name: str) -> bool:
        """Check whether a calculation can live on a given table."""
        if not base_column_refs:
            return True

        canonical_table = self._canonical_table_name(table_name)
        if not canonical_table:
            return False

        table_columns = self._table_columns_lookup.get(canonical_table.casefold(), set())
        return {column.casefold() for column in base_column_refs}.issubset(table_columns)

    def find_matching_tables(self, base_column_refs: set[str]) -> list[str]:
        """Find all tables that satisfy the base-column references."""
        if not base_column_refs:
            return list(self.table_columns_map.keys())

        wanted = {column.casefold() for column in base_column_refs}
        matches = []
        for table_name, columns in self._table_columns_lookup.items():
            if wanted.issubset(columns):
                matches.append(self._table_name_lookup[table_name])
        return matches

    def find_best_table(self, formula: str, fallback_table: Optional[str] = None) -> Optional[str]:
        """Pick the most likely target table for a calculation."""
        references = self.resolve_formula_references(formula)

        qualified_tables = []
        for ref in references:
            if ref.ref_type == ReferenceType.BASE_COLUMN and ref.qualifier:
                canonical = self._canonical_table_name(ref.qualifier)
                if canonical and canonical not in qualified_tables:
                    qualified_tables.append(canonical)

        if qualified_tables:
            return qualified_tables[0]

        base_columns, _, _ = self.categorize_references(references)
        matches = self.find_matching_tables(base_columns)
        if fallback_table and fallback_table in matches:
            return fallback_table
        if matches:
            return matches[0]
        return fallback_table

    def find_measure_dependencies(self, formula: str, measure_names: set[str]) -> list[str]:
        """Return referenced calculations that are already known measures."""
        if not formula or not measure_names:
            return []

        measure_lookup = {name.casefold(): name for name in measure_names}
        dependencies = []
        for ref_name in extract_select_references(formula):
            canonical = measure_lookup.get(ref_name.casefold())
            if canonical and canonical not in dependencies:
                dependencies.append(canonical)
        return dependencies

    def _canonical_table_name(self, table_name: Optional[str]) -> Optional[str]:
        if not table_name:
            return None
        return self._table_name_lookup.get(table_name.casefold())
