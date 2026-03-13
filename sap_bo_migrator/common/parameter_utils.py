"""Helpers for naming and typing Power BI prompt/parameter artifacts."""

from __future__ import annotations

import re
from typing import Any


def sanitize_parameter_name(raw_name: str | None) -> str:
    """Normalize a source prompt name into a stable ASCII identifier."""
    safe_name = re.sub(r"[^a-zA-Z0-9_]", "_", (raw_name or "").strip())
    if not safe_name:
        safe_name = "Parameter"
    if safe_name[0].isdigit():
        safe_name = f"p_{safe_name}"
    return safe_name


def parameter_table_name(raw_name: str | None) -> str:
    """Return the hidden lookup-table name used for one parameter."""
    return f"Parameter_{sanitize_parameter_name(raw_name)}"


def parameter_expression_name(raw_name: str | None) -> str:
    """Return the M expression/parameter name used in native queries."""
    safe_name = sanitize_parameter_name(raw_name)
    if safe_name.lower().startswith("p_"):
        return safe_name
    return f"p_{safe_name}"


def is_numeric_parameter_type(data_type: str | None) -> bool:
    """Return True when the source parameter should be treated as numeric."""
    normalized = (data_type or "").strip().lower()
    return normalized in {
        "integer",
        "int",
        "int32",
        "int64",
        "bigint",
        "smallint",
        "tinyint",
        "decimal",
        "double",
        "float",
        "numeric",
        "number",
    }


def coerce_parameter_literal(value: Any, *, numeric: bool) -> str:
    """Convert a source default value into an M/TMDL literal string."""
    if numeric:
        literal = str(value).strip() if value not in (None, "") else "0"
        try:
            float(literal.replace(",", ""))
        except ValueError:
            return "0"
        return literal

    escaped = str(value or "").replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'
