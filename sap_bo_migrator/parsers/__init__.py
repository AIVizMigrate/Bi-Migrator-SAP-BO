"""SAP BO Universe Parsers.

This module provides parsers for various SAP BusinessObjects file formats:

- UnxParser: For .unx files (UNX universes from Information Design Tool)
- UnvParser: For .unv files (Legacy Universe Designer files)
- DfxParser: For .dfx files (Data Foundation Layer from IDT)
- BlxParser: For .blx files (Business Layer from IDT)
- IdtProjectParser: Combined parser for IDT projects (BLX + DFX)
- CrystalReportParser: Combined parser for Crystal Reports (.rpt + .rdl)
"""

from .base_parser import BaseUniverseParser
from .column_parser_calculated import CalculatedFieldParser
from .crystal_report_parser import CrystalReportParser
from .unx_parser import UnxParser
from .unv_parser import UnvParser
from .unv_binary_parser import UnvBinaryParser
from .dfx_parser import DfxParser
from .blx_parser import BlxParser
from .idt_project_parser import (
    IdtProjectParser,
    parse_idt_project,
    parse_idt_directory,
)

__all__ = [
    # Base class
    "BaseUniverseParser",
    "CalculatedFieldParser",
    # Universe parsers
    "UnxParser",
    "UnvParser",
    "UnvBinaryParser",
    "CrystalReportParser",
    # IDT file parsers
    "DfxParser",
    "BlxParser",
    "IdtProjectParser",
    # Convenience functions
    "parse_idt_project",
    "parse_idt_directory",
    "get_parser_for_file",
]


def get_parser_for_file(file_path: str) -> BaseUniverseParser:
    """
    Get the appropriate parser based on file extension.

    Automatically detects binary vs XML format for .unv files.

    Args:
        file_path: Path to the universe file

    Returns:
        Parser instance for the file type

    Raises:
        ValueError: If file type is not supported

    Note:
        For IDT project files (.blx, .dfx), use IdtProjectParser directly
        or the parse_idt_project() / parse_idt_directory() functions.
    """
    file_lower = file_path.lower()
    if file_lower.endswith('.unx'):
        return UnxParser(file_path)
    elif file_lower.endswith('.unv'):
        if UnvBinaryParser.is_binary_unv(file_path):
            return UnvBinaryParser(file_path)
        return UnvParser(file_path)
    elif file_lower.endswith('.rpt') or file_lower.endswith('.rdl'):
        raise ValueError(
            "Crystal Reports migration requires both a .rpt and .rdl file. "
            "Use CrystalReportParser(rpt_path=..., rdl_path=...) or "
            "migrate_crystal_report(rpt_path=..., rdl_path=...)."
        )
    else:
        raise ValueError(
            f"Unsupported file type: {file_path}. "
            "Supported single-file inputs are .unx and .unv. "
            "For Crystal (.rpt + .rdl), use CrystalReportParser or "
            "migrate_crystal_report(). For .blx/.dfx files, use "
            "IdtProjectParser or parse_idt_project()."
        )
