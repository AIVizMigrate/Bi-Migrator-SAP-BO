"""Converter for SAP BO calculations to Power BI DAX expressions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from .dependency_resolver import DependencyResolver
from ..helpers.calculation_reference_resolver import CalculationReferenceResolver, ReferenceType
from .expression_converter import ExpressionConverter


@dataclass
class CalculationInfo:
    """Information about a SAP BO calculation."""

    formula: str
    caption: str
    datatype: str
    role: Optional[str] = None
    internal_name: Optional[str] = None
    is_measure: bool = False


class CalculationConverter:
    """
    Converts SAP BO calculations to DAX while surfacing dependency metadata.

    This intentionally mirrors Tableau's calculation converter boundary so the
    two migration flows stay structurally aligned.
    """

    def __init__(
        self,
        config: Optional[dict[str, Any]] = None,
        expression_converter: Optional[ExpressionConverter] = None,
        reference_resolver: Optional[CalculationReferenceResolver] = None,
        dependency_resolver: Optional[DependencyResolver] = None,
    ):
        self.config = config or {}
        self.expression_converter = expression_converter or ExpressionConverter(config=self.config)
        self.reference_resolver = reference_resolver
        self.dependency_resolver = dependency_resolver

    def convert_to_dax_with_dependencies(
        self,
        calc_info: CalculationInfo,
        table_name: str,
        calculation_tracker=None,
        column_mappings: Optional[dict[str, str]] = None,
        object_mappings: Optional[dict[str, str]] = None,
        measure_names: Optional[set[str]] = None,
    ) -> tuple[str, dict[str, Any]]:
        """Convert a SAP BO calculation to DAX and return dependency info."""
        del calculation_tracker

        dependencies: list[dict[str, Any]] = []
        measure_deps: list[str] = []
        expression_to_convert = calc_info.formula

        if self.dependency_resolver:
            expression_to_convert, dependency_info = self.dependency_resolver.substitute_dependencies(
                calc_info.formula,
                table_name,
            )
            dependencies = dependency_info.get("dependencies", [])
            measure_deps = dependency_info.get("measure_deps", [])
        else:
            references = (
                self.reference_resolver.resolve_formula_references(calc_info.formula)
                if self.reference_resolver
                else []
            )
            measure_lookup = {name.casefold(): name for name in (measure_names or set())}
            for ref in references:
                if ref.ref_type != ReferenceType.CALCULATION:
                    continue

                dependency = {
                    "sap_bo_name": ref.name,
                    "powerbi_name": ref.name,
                }
                dependencies.append(dependency)

                measure_name = measure_lookup.get(ref.name.casefold())
                if measure_name and measure_name not in measure_deps:
                    measure_deps.append(measure_name)

        object_type = "measure" if calc_info.is_measure or (calc_info.role or "").lower() == "measure" else "column"
        result = self.expression_converter.convert(
            expression=expression_to_convert,
            table_name=table_name,
            column_mappings=column_mappings,
            object_mappings=object_mappings,
            object_type=object_type,
        )

        if self.dependency_resolver and calc_info.internal_name:
            self.dependency_resolver.mark_converted(
                calc_info.internal_name,
                result.dax_expression,
            )

        dependency_info = {
            "dependencies": dependencies,
            "depends_on_measures": bool(measure_deps),
            "measure_deps": measure_deps,
            "used_ai": bool(getattr(result, "used_api", False) or getattr(result, "used_llm", False)),
        }

        return result.dax_expression, dependency_info

    def convert_to_dax(
        self,
        calc_info: CalculationInfo,
        table_name: str,
        column_mappings: Optional[dict[str, str]] = None,
        object_mappings: Optional[dict[str, str]] = None,
        measure_names: Optional[set[str]] = None,
    ) -> tuple[str, dict[str, Any]]:
        """Legacy wrapper for DAX conversion."""
        return self.convert_to_dax_with_dependencies(
            calc_info=calc_info,
            table_name=table_name,
            column_mappings=column_mappings,
            object_mappings=object_mappings,
            measure_names=measure_names,
        )
