"""
IDT Project Parser for SAP BO Migrator.

Parses SAP Information Design Tool (IDT) projects consisting of:
- BLX files (Business Layer) - semantic layer with dimensions, measures
- DFX files (Data Foundation Layer) - physical layer with tables, joins

This parser combines both files to create a complete BoUniverse model.
"""

from pathlib import Path
from typing import Optional, Union

from ..common.log_utils import log_info, log_debug, log_warning, log_error
from ..models import (
    BoUniverse,
    BoConnection,
    BoTable,
    BoColumn,
    BoJoin,
    BoObject,
    BoHierarchy,
    BoFilter,
)
from .blx_parser import BlxParser
from .dfx_parser import DfxParser


class IdtProjectParser:
    """
    Parser for SAP Information Design Tool (IDT) projects.

    Combines BLX (Business Layer) and DFX (Data Foundation Layer) files
    to create a complete BoUniverse model for migration.

    Usage:
        parser = IdtProjectParser(
            blx_path="path/to/business_layer.blx",
            dfx_path="path/to/data_foundation.dfx"
        )
        universe = parser.parse()
    """

    def __init__(
        self,
        blx_path: Optional[Union[str, Path]] = None,
        dfx_path: Optional[Union[str, Path]] = None,
        config: Optional[dict] = None,
    ):
        """
        Initialize the IDT Project parser.

        Args:
            blx_path: Path to the Business Layer file (.blx)
            dfx_path: Path to the Data Foundation Layer file (.dfx)
            config: Optional configuration dictionary

        Note:
            At least one of blx_path or dfx_path must be provided.
            For full migration, both files are recommended.
        """
        self.blx_path = str(blx_path) if blx_path else None
        self.dfx_path = str(dfx_path) if dfx_path else None
        self.config = config or {}

        if not self.blx_path and not self.dfx_path:
            raise ValueError("At least one of blx_path or dfx_path must be provided")

        self.warnings: list[str] = []
        self.errors: list[str] = []

        # Parsed components
        self.universe: Optional[BoUniverse] = None

    def parse(self) -> BoUniverse:
        """
        Parse the IDT project files and return a complete universe model.

        Returns:
            Parsed BoUniverse model

        Raises:
            ValueError: If parsing fails
        """
        log_info("Parsing IDT Project")

        # Initialize components
        tables: list[BoTable] = []
        joins: list[BoJoin] = []
        connection: Optional[BoConnection] = None
        objects: list[BoObject] = []
        hierarchies: list[BoHierarchy] = []
        filters: list[BoFilter] = []
        name = "IDT Project"
        description = ""

        # Parse DFX file (Data Foundation Layer)
        if self.dfx_path:
            log_info(f"Parsing Data Foundation: {self.dfx_path}")
            try:
                dfx_parser = DfxParser(self.dfx_path, self.config)
                tables, joins, connection = dfx_parser.parse()
                self.warnings.extend(dfx_parser.get_warnings())
                self.errors.extend(dfx_parser.get_errors())

                # Use DFX name as fallback
                if dfx_parser.name:
                    name = dfx_parser.name

            except Exception as e:
                error_msg = f"Failed to parse DFX file: {e}"
                self.errors.append(error_msg)
                log_error(error_msg)

        # Parse BLX file (Business Layer)
        if self.blx_path:
            log_info(f"Parsing Business Layer: {self.blx_path}")
            try:
                blx_parser = BlxParser(self.blx_path, self.config)
                objects, hierarchies, filters, blx_name, blx_description = blx_parser.parse()
                self.warnings.extend(blx_parser.get_warnings())
                self.errors.extend(blx_parser.get_errors())

                # BLX name takes precedence
                if blx_name:
                    name = blx_name
                if blx_description:
                    description = blx_description

            except Exception as e:
                error_msg = f"Failed to parse BLX file: {e}"
                self.errors.append(error_msg)
                log_error(error_msg)

        # If we only have DFX, generate objects from columns
        if tables and not objects:
            log_info("No business layer found, generating objects from tables")
            objects = self._generate_objects_from_tables(tables)

        # Build the universe model
        self.universe = BoUniverse(
            name=name,
            description=description,
            connection=connection,
            tables=tables,
            joins=joins,
            objects=objects,
            hierarchies=hierarchies,
            filters=filters,
            file_type='idt',
            version=None,
            created_by=None,
            modified_date=None,
        )

        log_info(f"IDT Project parsed: {len(tables)} tables, {len(joins)} joins, "
                 f"{len(objects)} objects, {len(hierarchies)} hierarchies")

        return self.universe

    def _generate_objects_from_tables(self, tables: list[BoTable]) -> list[BoObject]:
        """
        Generate business objects from table columns when no BLX is provided.

        Args:
            tables: List of parsed tables

        Returns:
            List of generated BoObject instances
        """
        objects = []

        for table in tables:
            for column in table.columns:
                # Create dimension for each column
                expression = f"{table.name}.{column.name}"

                obj = BoObject(
                    name=column.name,
                    expression=expression,
                    data_type=column.data_type,
                    object_type='dimension',
                    description=column.description,
                    folder_path=table.name,
                )
                objects.append(obj)

        return objects

    def get_warnings(self) -> list[str]:
        """Get all warnings generated during parsing."""
        return self.warnings.copy()

    def get_errors(self) -> list[str]:
        """Get all errors generated during parsing."""
        return self.errors.copy()

    @classmethod
    def from_directory(
        cls,
        directory: Union[str, Path],
        config: Optional[dict] = None,
    ) -> "IdtProjectParser":
        """
        Create a parser by scanning a directory for BLX and DFX files.

        Args:
            directory: Path to directory containing IDT project files
            config: Optional configuration dictionary

        Returns:
            IdtProjectParser instance

        Raises:
            FileNotFoundError: If no BLX or DFX files found
        """
        dir_path = Path(directory)
        if not dir_path.is_dir():
            raise FileNotFoundError(f"Directory not found: {directory}")

        # Find BLX and DFX files
        blx_files = list(dir_path.glob("*.blx"))
        dfx_files = list(dir_path.glob("*.dfx"))

        if not blx_files and not dfx_files:
            raise FileNotFoundError(f"No BLX or DFX files found in: {directory}")

        blx_path = blx_files[0] if blx_files else None
        dfx_path = dfx_files[0] if dfx_files else None

        log_info(f"Found BLX: {blx_path}")
        log_info(f"Found DFX: {dfx_path}")

        return cls(blx_path=blx_path, dfx_path=dfx_path, config=config)


def parse_idt_project(
    blx_path: Optional[str] = None,
    dfx_path: Optional[str] = None,
    config: Optional[dict] = None,
) -> BoUniverse:
    """
    Convenience function to parse an IDT project.

    Args:
        blx_path: Path to Business Layer file (.blx)
        dfx_path: Path to Data Foundation Layer file (.dfx)
        config: Optional configuration

    Returns:
        Parsed BoUniverse model
    """
    parser = IdtProjectParser(blx_path=blx_path, dfx_path=dfx_path, config=config)
    return parser.parse()


def parse_idt_directory(
    directory: str,
    config: Optional[dict] = None,
) -> BoUniverse:
    """
    Convenience function to parse an IDT project from a directory.

    Args:
        directory: Path to directory containing BLX/DFX files
        config: Optional configuration

    Returns:
        Parsed BoUniverse model
    """
    parser = IdtProjectParser.from_directory(directory, config=config)
    return parser.parse()
