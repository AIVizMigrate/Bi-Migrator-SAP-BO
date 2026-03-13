"""Parser for calculated fields in SAP BO universes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from ..common.calculation_utils import is_actual_calculation
from ..helpers.calculation_classifier import CalculationClassifier, CalculationType
from ..helpers.calculation_reference_resolver import (
    CalculationReference,
    CalculationReferenceResolver,
    build_table_columns_map,
)
from ..models import BoObject, BoUniverse, PbiTable


@dataclass
class ParsedCalculation:
    """Normalized calculation metadata used by the SAP BO pipeline."""

    obj: BoObject
    table_name: str
    calculation_type: CalculationType
    references: list[CalculationReference] = field(default_factory=list)
    depends_on_measures: bool = False
    measure_deps: list[str] = field(default_factory=list)


class CalculatedFieldParser:
    """Extracts and classifies SAP BO calculations using Tableau-like stages."""

    def __init__(
        self,
        calculation_classifier: Optional[CalculationClassifier] = None,
        reference_resolver: Optional[CalculationReferenceResolver] = None,
    ):
        self.calculation_classifier = calculation_classifier or CalculationClassifier()
        self.reference_resolver = reference_resolver

    def extract_calculations(
        self,
        universe: BoUniverse,
        tables: list[PbiTable],
    ) -> list[ParsedCalculation]:
        """Extract all actual calculations from the universe and classify them."""
        if not tables:
            return []

        actual_objects = [
            obj for obj in universe.objects
            if obj.expression and is_actual_calculation(obj.expression)
        ]
        if not actual_objects:
            return []

        if self.reference_resolver is None:
            self.reference_resolver = CalculationReferenceResolver(
                table_columns_map=build_table_columns_map(tables),
                all_calculation_names={obj.name for obj in actual_objects},
                parameter_names=set(),
            )

        fallback_table = self._find_fact_table_name(tables)
        parsed_calculations: list[ParsedCalculation] = []

        for obj in actual_objects:
            references = self.reference_resolver.resolve_formula_references(obj.expression)
            table_name = self.reference_resolver.find_best_table(
                obj.expression,
                fallback_table=fallback_table,
            )
            if not table_name:
                continue

            calc_type = self.calculation_classifier.classify_calculation(
                formula=obj.expression,
                role=obj.object_type,
                datatype=obj.data_type,
                caption=obj.name,
                aggregation=obj.aggregation,
            )
            parsed_calculations.append(
                ParsedCalculation(
                    obj=obj,
                    table_name=table_name,
                    calculation_type=calc_type,
                    references=references,
                )
            )

        measure_names = {
            entry.obj.name
            for entry in parsed_calculations
            if entry.calculation_type == CalculationType.MEASURE
        }

        changed = True
        while changed:
            changed = False
            for entry in parsed_calculations:
                if entry.calculation_type == CalculationType.MEASURE:
                    continue

                measure_deps = self.reference_resolver.find_measure_dependencies(
                    entry.obj.expression,
                    measure_names,
                )
                if measure_deps:
                    entry.calculation_type = CalculationType.MEASURE
                    entry.depends_on_measures = True
                    entry.measure_deps = measure_deps
                    measure_names.add(entry.obj.name)
                    changed = True

        return parsed_calculations

    def extract_columns_and_measures(
        self,
        universe: BoUniverse,
        pbi_table_name: str,
        tables: list[PbiTable],
    ) -> tuple[list[ParsedCalculation], list[ParsedCalculation]]:
        """
        Extract calculations assigned to a given Power BI table.

        The name mirrors Tableau's parser entry point, but returns parsed
        calculation metadata for SAP BO.
        """
        parsed = self.extract_calculations(universe, tables)
        columns = [
            entry for entry in parsed
            if entry.table_name == pbi_table_name and entry.calculation_type == CalculationType.CALCULATED_COLUMN
        ]
        measures = [
            entry for entry in parsed
            if entry.table_name == pbi_table_name and entry.calculation_type == CalculationType.MEASURE
        ]
        return columns, measures

    @staticmethod
    def _find_fact_table_name(tables: list[PbiTable]) -> Optional[str]:
        for table in tables:
            if "fact" in table.name.lower():
                return table.name
        return tables[0].name if tables else None
