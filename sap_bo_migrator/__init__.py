"""
SAP BusinessObjects to Power BI Migrator.

This package provides tools for migrating SAP BusinessObjects
Universe files (.unx, .unv), Crystal Reports (.rpt + .rdl), and IDT projects
(.blx, .dfx) to Power BI artifacts.

Example usage:
    from sap_bo_migrator import (
        migrate_single_universe,
        migrate_crystal_report,
        migrate_idt_project,
    )

    # Universe file migration
    result = migrate_single_universe(
        input_path="path/to/universe.unx",
        output_dir="path/to/output",
    )

    # Crystal Reports migration
    result = migrate_crystal_report(
        rpt_path="path/to/report.rpt",
        rdl_path="path/to/report.rdl",
        output_dir="path/to/output",
    )

    # IDT project migration (BLX + DFX)
    result = migrate_idt_project(
        blx_path="path/to/project.blx",
        dfx_path="path/to/project.dfx",
        output_dir="path/to/output",
    )

    if result.success:
        print(f"Migration complete: {result.output_path}")
    else:
        print(f"Migration failed: {result.errors}")
"""

__version__ = "0.1.0"
__author__ = "BI Migrator Team"

from .main import (
    migrate_single_universe,
    migrate_crystal_report,
    migrate_idt_project,
    SapBoMigrator,
)
from .models import (
    MigrationResult,
    MigrationError,
    MigrationWarning,
    BoUniverse,
    PbiModel,
)

__all__ = [
    # Main entry points
    "migrate_single_universe",
    "migrate_crystal_report",
    "migrate_idt_project",
    "SapBoMigrator",
    # Models
    "MigrationResult",
    "MigrationError",
    "MigrationWarning",
    "BoUniverse",
    "PbiModel",
    # Version
    "__version__",
]
