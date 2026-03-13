"""
Calculation Synchronization Module

Syncs SAP BO calculations from calculations.json into individual table_*.json
files so the extracted artifact flow matches Tableau's pipeline.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Optional

from ..common.websocket_client import logging_helper
from .calculation_classifier import (
    CalculationClassifier,
    CalculationType,
    classify_calculation_from_tracker_entry,
)


class CalculationSynchronizer:
    """Synchronizes calculations.json into table JSON files."""

    def __init__(self, logger: Optional[logging.Logger] = None):
        self.logger = logger or logging.getLogger(__name__)
        self.classifier = CalculationClassifier(self.logger)

    def sync_calculations_to_tables(self, extracted_dir: Path) -> dict[str, int]:
        calculations_file = extracted_dir / "calculations.json"
        if not calculations_file.exists():
            self.logger.warning("No calculations.json found at %s", calculations_file)
            return {}

        with open(calculations_file, "r", encoding="utf-8") as handle:
            calculations_data = json.load(handle)

        calculations = calculations_data.get("calculations", [])
        if not calculations:
            self.logger.info("No calculations to sync")
            return {}

        calculations = self._deduplicate_measures(calculations)
        table_calculations = self._group_by_table(calculations)
        stats: dict[str, int] = {}
        total_tables = len(table_calculations)

        for index, (table_name, table_calcs) in enumerate(table_calculations.items(), start=1):
            progress = 79 + int((index / max(total_tables, 1)) * 3)
            progress_msg = (
                f"Syncing calculations for table {index}/{total_tables}: "
                f"{table_name} ({len(table_calcs)} calculations)"
            )
            logging_helper(
                progress_msg,
                progress=progress,
                phase="generation",
                step_name="sync_calculations",
                options={
                    "table_name": table_name,
                    "table_index": index,
                    "total_tables": total_tables,
                    "calculation_count": len(table_calcs),
                },
            )
            stats[table_name] = self._sync_table_calculations(extracted_dir, table_name, table_calcs)

        return stats

    def _deduplicate_measures(self, calculations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Mirror Tableau's cross-table measure deduplication policy."""
        measures: dict[str, list[dict[str, Any]]] = {}
        calculated_columns: list[dict[str, Any]] = []

        for calc in calculations:
            formula_type = calc.get("FormulaTypeBO", "")
            power_bi_name = (
                calc.get("PowerBIName")
                or calc.get("FormulaCaptionBO")
                or calc.get("BOName")
                or ""
            ).lower()
            is_measure = (
                formula_type == "measure"
                or calc.get("FormulaDax", "").strip().startswith("VAR")
            )
            if is_measure:
                measures.setdefault(power_bi_name, []).append(calc)
            else:
                calculated_columns.append(calc)

        deduplicated = calculated_columns.copy()
        duplicates_found = 0

        for measure_name, instances in measures.items():
            if len(instances) <= 1:
                deduplicated.append(instances[0])
                continue

            duplicates_found += 1
            scored = []
            for calc in instances:
                table_name = calc.get("TableName", "")
                score = ord(table_name[0].lower()) if table_name else 0
                scored.append((score, table_name.lower(), calc))

            scored.sort(key=lambda item: (item[0], item[1]))
            best_calc = scored[0][2]
            deduplicated.append(best_calc)

            kept_table = best_calc.get("TableName", "Unknown")
            removed_tables = [item[2].get("TableName", "Unknown") for item in scored[1:]]
            self.logger.info(
                "Deduplicated measure '%s' kept in '%s', removed from: %s",
                measure_name,
                kept_table,
                removed_tables,
            )

        if duplicates_found > 0:
            self.logger.info(
                "Deduplicated %s measures (reduced from %s to %s calculations)",
                duplicates_found,
                len(calculations),
                len(deduplicated),
            )

        return deduplicated

    def _group_by_table(self, calculations: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for calc in calculations:
            table_name = calc.get("TableName")
            if not table_name:
                self.logger.warning(
                    "Calculation missing TableName: %s",
                    calc.get("FormulaCaptionBO") or calc.get("BOName"),
                )
                continue
            grouped.setdefault(table_name, []).append(calc)
        return grouped

    def _sync_table_calculations(
        self,
        extracted_dir: Path,
        table_name: str,
        calculations: list[dict[str, Any]],
    ) -> int:
        table_file = extracted_dir / f"table_{self._sanitize_filename(table_name)}.json"
        if not table_file.exists():
            self.logger.warning("Table JSON not found: %s", table_file)
            return 0

        with open(table_file, "r", encoding="utf-8") as handle:
            table_json = json.load(handle)

        columns = table_json.setdefault("columns", [])
        measures = table_json.setdefault("measures", [])
        existing_columns = {col.get("source_name") or col.get("name") for col in columns}
        existing_measures = {measure.get("source_name") or measure.get("name") for measure in measures}

        existing_columns_sanitized_exprs: dict[str, set[str]] = {}
        for column in columns:
            name = column.get("source_name")
            if not name or not column.get("is_calculated"):
                continue
            sanitized = self._sanitize_tmdl_name_preserve_spaces(name)
            expr = column.get("source_column") or column.get("expression")
            existing_columns_sanitized_exprs.setdefault(sanitized, set()).add(self._expr_key(expr))

        existing_measures_sanitized_exprs: dict[str, set[str]] = {}
        for measure in measures:
            name = measure.get("source_name") or measure.get("name")
            if not name:
                continue
            sanitized = self._sanitize_tmdl_name_preserve_spaces(name)
            expr = measure.get("expression")
            existing_measures_sanitized_exprs.setdefault(sanitized, set()).add(self._expr_key(expr))

        existing_columns_sanitized = set(existing_columns_sanitized_exprs.keys())
        existing_columns_cf = {(name or "").casefold() for name in existing_columns}
        existing_columns_sanitized_cf = {(name or "").casefold() for name in existing_columns_sanitized}
        existing_all_columns_cf = set(existing_columns_cf | existing_columns_sanitized_cf)
        existing_measures_sanitized = set(existing_measures_sanitized_exprs.keys())

        added = 0
        for calc in calculations:
            calc_type = classify_calculation_from_tracker_entry(calc, self.classifier)
            dax_expression = calc.get("FormulaDax", "")
            display_name = calc.get("PowerBIName") or calc.get("FormulaCaptionBO") or calc.get("BOName")
            if not display_name:
                continue
            if not dax_expression or dax_expression.startswith("/* ERROR"):
                dax_expression = f"/* SAP BO FORMULA: {calc.get('FormulaBO', '')} */ BLANK()"

            if calc_type == CalculationType.MEASURE:
                sanitized_name = self._sanitize_tmdl_name_preserve_spaces(display_name)
                expr_key = self._expr_key(dax_expression)
                if sanitized_name in existing_measures_sanitized_exprs:
                    if expr_key in existing_measures_sanitized_exprs[sanitized_name]:
                        self.logger.debug(
                            "Skipped duplicate MEASURE (same name and expression): %s",
                            display_name,
                        )
                        continue
                    final_name = self._unique_name(
                        sanitized_name,
                        existing_measures_sanitized | {name for name in existing_measures if name},
                    )
                    self.logger.info(
                        "Renaming MEASURE '%s' to '%s' to avoid collision with different expression",
                        display_name,
                        final_name,
                    )
                else:
                    final_name = sanitized_name

                measures.append(self._create_measure_data(calc, final_name, dax_expression))
                existing_measures.add(final_name)
                existing_measures_sanitized.add(final_name)
                existing_measures_sanitized_exprs.setdefault(final_name, set()).add(expr_key)
                added += 1
                continue

            sanitized_name = self._sanitize_tmdl_name_preserve_spaces(display_name)
            expr_key = self._expr_key(dax_expression)
            if sanitized_name in existing_columns_sanitized_exprs:
                if expr_key in existing_columns_sanitized_exprs[sanitized_name]:
                    self.logger.debug(
                        "Skipped duplicate CALCULATED COLUMN (same name and expression): %s",
                        display_name,
                    )
                    continue
                final_name = self._unique_name(
                    sanitized_name,
                    existing_columns_sanitized | {name for name in existing_columns if name},
                )
                self.logger.info(
                    "Renaming CALCULATED COLUMN '%s' to '%s' to avoid collision with different expression",
                    display_name,
                    final_name,
                )
            else:
                if sanitized_name.casefold() in existing_all_columns_cf:
                    final_name = self._unique_name_ci(sanitized_name, existing_all_columns_cf)
                    self.logger.info(
                        "Renaming CALCULATED COLUMN '%s' to '%s' to avoid case-insensitive name collision",
                        display_name,
                        final_name,
                    )
                else:
                    final_name = sanitized_name

            columns.append(self._create_calculated_column_data(calc, final_name, dax_expression))
            existing_columns.add(final_name)
            existing_columns_sanitized.add(final_name)
            existing_columns_sanitized_exprs.setdefault(final_name, set()).add(expr_key)
            existing_all_columns_cf.add(final_name.casefold())
            added += 1

        with open(table_file, "w", encoding="utf-8") as handle:
            json.dump(table_json, handle, indent=2, ensure_ascii=False)

        return added

    def _create_measure_data(
        self,
        calc: dict[str, Any],
        display_name: str,
        dax_expression: str,
    ) -> dict[str, Any]:
        return {
            "source_name": display_name,
            "expression": dax_expression,
            "description": f"Converted from SAP BO calculation: {calc.get('FormulaBO', '')}",
            "format_string": None,
            "is_hidden": False,
            "bo_name": calc.get("BOName") or calc.get("FormulaCaptionBO"),
            "formula_bo": calc.get("FormulaBO", ""),
        }

    def _create_calculated_column_data(
        self,
        calc: dict[str, Any],
        display_name: str,
        dax_expression: str,
    ) -> dict[str, Any]:
        datatype = calc.get("DataType", "string")
        return {
            "source_name": display_name,
            "pbi_datatype": datatype,
            "source_column": dax_expression,
            "expression": dax_expression,
            "description": f"Converted from SAP BO calculation: {calc.get('FormulaBO', '')}",
            "format_string": None,
            "is_hidden": False,
            "summarize_by": "sum" if datatype in {"int64", "double", "decimal"} else "none",
            "dataCategory": None,
            "is_calculated": True,
            "is_data_type_inferred": False,
            "bo_name": calc.get("BOName") or calc.get("FormulaCaptionBO"),
            "formula_bo": calc.get("FormulaBO", ""),
            "relationship_info": None,
        }

    @staticmethod
    def _calc_key(name: Optional[str], expression: Optional[str]) -> tuple[str, str]:
        normalized_name = (name or "").strip().casefold()
        normalized_expression = " ".join((expression or "").split())
        return normalized_name, normalized_expression

    @staticmethod
    def _expr_key(expression: Optional[str]) -> str:
        return " ".join((expression or "").strip().split())

    @staticmethod
    def _unique_name(base: str, existing: set[str]) -> str:
        if base not in existing:
            return base
        index = 2
        while True:
            candidate = f"{base} ({index})"
            if candidate not in existing:
                return candidate
            index += 1

    @staticmethod
    def _unique_name_ci(base: str, existing_casefold: set[str]) -> str:
        if base.casefold() not in existing_casefold:
            return base
        index = 2
        while True:
            candidate = f"{base} ({index})"
            if candidate.casefold() not in existing_casefold:
                return candidate
            index += 1

    @staticmethod
    def _sanitize_tmdl_name_preserve_spaces(name: str, max_length: int = 128) -> str:
        if name is None:
            return "Unnamed_Field"
        cleaned = name.replace("\n", " ").replace("\r", " ").replace("\t", " ")
        if not cleaned:
            cleaned = "Unnamed_Field"
        if len(cleaned) > max_length:
            cleaned = cleaned[:max_length]
        return cleaned

    @staticmethod
    def _sanitize_filename(name: str) -> str:
        invalid_chars = '<>:"/\\|?*'
        result = name
        for char in invalid_chars:
            result = result.replace(char, "_")
        return result


def sync_calculations(extracted_dir: Path, logger: Optional[logging.Logger] = None) -> dict[str, int]:
    """Convenience wrapper for calculation synchronization."""
    return CalculationSynchronizer(logger).sync_calculations_to_tables(extracted_dir)
