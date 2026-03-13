"""
Calculation Classifier Module

Determines whether a SAP BO calculation should become a DAX Measure or Calculated Column.
This mirrors Tableau's module boundary so the migration pipelines stay comparable.
"""

from __future__ import annotations

import logging
import re
from enum import Enum
from typing import Any, Optional

from ..common.calculation_utils import is_actual_calculation, is_measure_seed


class CalculationType(Enum):
    """Type of calculation in Power BI."""

    MEASURE = "measure"
    CALCULATED_COLUMN = "calculated_column"


class CalculationClassifier:
    """
    Classifies SAP BO calculations into measures or calculated columns.

    SAP BO does not expose the same formula language as Tableau, but the
    Power BI modeling rule is the same: anything that is inherently aggregated
    or depends on a measure must become a measure.
    """

    ROW_LEVEL_PATTERNS = [
        r"\bCASE\b",
        r"\bWHEN\b",
        r"\bCOALESCE\s*\(",
        r"\bIF\s*\(",
        r"\bIIF\s*\(",
        r"\bLEFT\s*\(",
        r"\bRIGHT\s*\(",
        r"\bSUBSTR(?:ING)?\s*\(",
        r"\bUPPER\s*\(",
        r"\bLOWER\s*\(",
        r"\bTRIM\s*\(",
        r"\bROUND\s*\(",
        r"\bABS\s*\(",
        r"\bFORMAT\s*\(",
        r"\bYEAR\s*\(",
        r"\bMONTH\s*\(",
        r"\bDAY\s*\(",
    ]

    def __init__(self, logger: Optional[logging.Logger] = None):
        self.logger = logger or logging.getLogger(__name__)

    def classify_calculation(
        self,
        formula: str,
        role: Optional[str] = None,
        datatype: Optional[str] = None,
        caption: Optional[str] = None,
        aggregation: Optional[str] = None,
        depends_on_measures: bool = False,
    ) -> CalculationType:
        """Classify a SAP BO expression as a measure or calculated column."""
        role_lower = (role or "").lower()

        if depends_on_measures:
            self.logger.debug("Classification: MEASURE (depends on measure) - %s", caption)
            return CalculationType.MEASURE

        if role_lower in {"measure", "indicator"}:
            self.logger.debug("Classification: MEASURE (explicit role) - %s", caption)
            return CalculationType.MEASURE

        if is_measure_seed(formula, role, aggregation):
            self.logger.debug("Classification: MEASURE (seed measure) - %s", caption)
            return CalculationType.MEASURE

        if self._is_row_level_transformation(formula):
            self.logger.debug("Classification: CALCULATED_COLUMN (row-level) - %s", caption)
            return CalculationType.CALCULATED_COLUMN

        if self._is_categorical_attribute(formula, datatype):
            self.logger.debug("Classification: CALCULATED_COLUMN (categorical) - %s", caption)
            return CalculationType.CALCULATED_COLUMN

        if not is_actual_calculation(formula):
            self.logger.debug("Classification: CALCULATED_COLUMN (not actual calc) - %s", caption)
            return CalculationType.CALCULATED_COLUMN

        self.logger.debug("Classification: CALCULATED_COLUMN (default) - %s", caption)
        return CalculationType.CALCULATED_COLUMN

    def _is_row_level_transformation(self, formula: str) -> bool:
        if not formula:
            return False

        for pattern in self.ROW_LEVEL_PATTERNS:
            if re.search(pattern, formula, re.IGNORECASE):
                return True

        if re.search(r"(?<![\w.])[-+*/](?![\w.])", formula):
            if not is_measure_seed(formula):
                return True

        return False

    def _is_categorical_attribute(self, formula: str, datatype: Optional[str]) -> bool:
        if not formula:
            return False

        formula_upper = formula.upper()
        if datatype == "string" and ("||" in formula or "+" in formula or "CONCAT" in formula_upper):
            return True

        if datatype == "string" and ("CASE" in formula_upper or "COALESCE" in formula_upper):
            return True

        return False

    def get_summarize_by(self, calc_type: CalculationType, datatype: Optional[str] = None) -> str:
        """Return summarizeBy compatible value for extracted JSON artifacts."""
        if calc_type == CalculationType.MEASURE:
            return "sum" if datatype in {"int64", "double", "decimal"} else "none"
        return "sum" if datatype in {"int64", "double", "decimal"} else "none"


def classify_calculation_from_tracker_entry(
    calc_entry: dict[str, Any],
    classifier: Optional[CalculationClassifier] = None,
) -> CalculationType:
    """Classify a calculation entry from SAP BO calculations.json."""
    if classifier is None:
        classifier = CalculationClassifier()

    formula = calc_entry.get("FormulaBO", "") or calc_entry.get("FormulaTableau", "")
    formula_type = calc_entry.get("FormulaTypeBO") or calc_entry.get("FormulaTypeTableau")
    caption = calc_entry.get("FormulaCaptionBO") or calc_entry.get("FormulaCaptionTableau")
    datatype = calc_entry.get("DataType", "string")
    aggregation = calc_entry.get("Aggregation")

    if formula_type == "measure":
        return CalculationType.MEASURE

    role = "measure" if formula_type == "measure" else calc_entry.get("Role")
    depends_on_measures = bool(calc_entry.get("DependsOnMeasures"))

    return classifier.classify_calculation(
        formula=formula,
        role=role,
        datatype=datatype,
        caption=caption,
        aggregation=aggregation,
        depends_on_measures=depends_on_measures,
    )
