"""
Dependency resolver for SAP BO calculations.

Uses a Tableau-like dependency graph so calculation conversion can happen
in dependency order and @Select(...) references can be substituted with
final Power BI calculation names before DAX conversion.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Optional


_SELECT_PATTERN = re.compile(r"@Select\s*\(\s*([^)]+?)\s*\)", re.IGNORECASE)


@dataclass
class CalculationNode:
    """Represents a calculation in the dependency graph."""

    internal_name: str
    sap_bo_name: str
    powerbi_name: str
    formula: str
    table_name: str
    dependencies: set[str] = field(default_factory=set)
    is_converted: bool = False
    dax_formula: Optional[str] = None
    is_measure: bool = False
    data_type: str = "string"
    order_index: int = 0


class DependencyResolver:
    """
    Pre-computes conversion order using topological sort.

    Unlike Tableau, SAP BO formulas reference calculations through @Select(...)
    and calculation captions are not guaranteed to be globally unique. The
    resolver therefore stores a unique internal id per calculation while
    matching @Select names heuristically to the best candidate.
    """

    def __init__(self, calculations: list[dict[str, Any]]):
        self.nodes: dict[str, CalculationNode] = {}
        self.name_index: dict[str, list[str]] = {}
        self.conversion_order: list[str] = []
        self._build_graph(calculations)

    def _build_graph(self, calculations: list[dict[str, Any]]) -> None:
        for index, calc in enumerate(calculations):
            internal_name = calc.get("InternalName") or f"calc_{index}"
            sap_bo_name = calc.get("BOName") or calc.get("FormulaCaptionBO") or internal_name
            if not sap_bo_name:
                continue

            node = CalculationNode(
                internal_name=internal_name,
                sap_bo_name=sap_bo_name,
                powerbi_name=calc.get("PowerBIName", sap_bo_name),
                formula=calc.get("FormulaBO", ""),
                table_name=calc.get("TableName", ""),
                is_converted=calc.get("Status") == "converted",
                dax_formula=calc.get("FormulaDax"),
                is_measure=(calc.get("FormulaTypeBO", "").lower() == "measure"),
                data_type=calc.get("DataType", "string"),
                order_index=index,
            )
            self.nodes[internal_name] = node
            self.name_index.setdefault(sap_bo_name.casefold(), []).append(internal_name)

        for internal_name, node in self.nodes.items():
            dependency_ids = set()
            for ref_name in self._extract_select_names(node.formula):
                dep_id = self._resolve_reference(ref_name, current_table=node.table_name)
                if dep_id and dep_id != internal_name:
                    dependency_ids.add(dep_id)
            node.dependencies = dependency_ids

        logging.info("Built SAP BO dependency graph with %s calculations", len(self.nodes))

    def get_conversion_order(self) -> list[str]:
        """Return calculations in dependency order."""
        if self.conversion_order:
            return self.conversion_order

        in_degree: dict[str, int] = {}
        dependents: dict[str, set[str]] = {}

        for internal_name, node in self.nodes.items():
            valid_deps = node.dependencies & set(self.nodes.keys())
            in_degree[internal_name] = len(valid_deps)
            for dep in valid_deps:
                dependents.setdefault(dep, set()).add(internal_name)

        queue = [
            internal_name
            for internal_name, degree in in_degree.items()
            if degree == 0
        ]
        queue.sort(key=lambda name: self.nodes[name].order_index)
        order: list[str] = []

        while queue:
            current = queue.pop(0)
            order.append(current)
            for dependent in sorted(
                dependents.get(current, set()),
                key=lambda name: self.nodes[name].order_index,
            ):
                in_degree[dependent] -= 1
                if in_degree[dependent] == 0:
                    queue.append(dependent)

        if len(order) != len(self.nodes):
            remaining = sorted(
                set(self.nodes.keys()) - set(order),
                key=lambda name: self.nodes[name].order_index,
            )
            logging.warning("Circular dependencies detected in SAP BO calculations: %s", remaining)
            order.extend(remaining)

        self.conversion_order = order
        return order

    def get_unconverted_in_order(self) -> list[str]:
        """Return unconverted calculations in dependency order."""
        return [
            internal_name
            for internal_name in self.get_conversion_order()
            if not self.nodes[internal_name].is_converted
        ]

    def substitute_dependencies(self, formula: str, table_name: str) -> tuple[str, dict[str, Any]]:
        """
        Replace @Select(...) references with Power BI calculation names.

        Measures are referenced unqualified as [Measure Name] so later cross-table
        deduplication does not invalidate the reference. Calculated columns are
        qualified when the dependency lives on a different table.
        """
        dependencies: list[dict[str, Any]] = []

        def replace_select(match: re.Match[str]) -> str:
            ref_name = self._normalize_select_reference(match.group(1))
            dependency_id = self._resolve_reference(ref_name, current_table=table_name)
            if not dependency_id or dependency_id not in self.nodes:
                return match.group(0)

            node = self.nodes[dependency_id]
            if node.is_measure:
                replacement = f"[{node.powerbi_name}]"
            elif node.table_name and node.table_name != table_name:
                replacement = f"'{node.table_name}'[{node.powerbi_name}]"
            else:
                replacement = f"[{node.powerbi_name}]"

            dependencies.append({
                "sap_bo_name": node.sap_bo_name,
                "powerbi_name": node.powerbi_name,
                "table_name": node.table_name or table_name,
                "is_measure": node.is_measure,
                "data_type": node.data_type,
            })
            return replacement

        substituted = _SELECT_PATTERN.sub(replace_select, formula or "")
        depends_on_measures = any(dep.get("is_measure", False) for dep in dependencies)
        return substituted, {
            "dependencies": dependencies,
            "depends_on_measures": depends_on_measures,
            "measure_deps": [
                dep["powerbi_name"]
                for dep in dependencies
                if dep.get("is_measure")
            ],
        }

    def mark_converted(self, internal_name: str, dax_formula: str) -> None:
        """Mark a calculation as converted."""
        node = self.nodes.get(internal_name)
        if not node:
            return
        node.is_converted = True
        node.dax_formula = dax_formula

    def detect_cycles(self) -> list[list[str]]:
        """Detect cycles in the dependency graph."""
        cycles: list[list[str]] = []
        visited: set[str] = set()
        rec_stack: set[str] = set()

        def dfs(node_id: str, path: list[str]) -> None:
            visited.add(node_id)
            rec_stack.add(node_id)
            path.append(node_id)

            for dep in self.nodes[node_id].dependencies:
                if dep not in self.nodes:
                    continue
                if dep not in visited:
                    dfs(dep, path.copy())
                elif dep in rec_stack:
                    cycle_start = path.index(dep)
                    cycles.append(path[cycle_start:] + [dep])

            rec_stack.remove(node_id)

        for node_id in self.nodes:
            if node_id not in visited:
                dfs(node_id, [])

        return cycles

    def _extract_select_names(self, formula: str) -> list[str]:
        return [
            self._normalize_select_reference(match.group(1))
            for match in _SELECT_PATTERN.finditer(formula or "")
        ]

    def _resolve_reference(self, ref_name: str, current_table: str) -> Optional[str]:
        candidates = self.name_index.get(ref_name.casefold(), [])
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]

        same_table = [
            candidate
            for candidate in candidates
            if self.nodes[candidate].table_name == current_table
        ]
        if len(same_table) == 1:
            return same_table[0]
        if same_table:
            candidates = same_table

        candidates = sorted(candidates, key=lambda candidate: self.nodes[candidate].order_index)
        return candidates[0]

    @staticmethod
    def _normalize_select_reference(raw_reference: str) -> str:
        ref = raw_reference.strip().strip("'\"")
        if "\\" in ref:
            ref = ref.split("\\")[-1].strip()
        return ref
