"""
UNV Parser for SAP BO Migrator.

Parses UNV files created with SAP Universe Design Tool (UDT) - legacy format.
"""

from typing import Optional
from xml.etree import ElementTree as ET

from ..common.log_utils import log_info, log_debug, log_warning
from ..common.xml_helpers import (
    get_element_text,
    get_element_attr,
    find_elements,
    find_element,
)
from ..models import (
    BoUniverse,
    BoConnection,
    BoTable,
    BoColumn,
    BoJoin,
    BoObject,
    BoHierarchy,
)
from .base_parser import BaseUniverseParser


class UnvParser(BaseUniverseParser):
    """
    Parser for UNV files (Universe Design Tool - Legacy format).

    UNV files are the older universe format from BusinessObjects
    (pre-BI 4.x) and early SAP BI 4.x versions.

    Note: UNV format can vary significantly between versions.
    This parser handles common XML-based UNV formats.
    """

    def parse(self) -> BoUniverse:
        """
        Parse UNV file and return universe model.

        Returns:
            Parsed BoUniverse model
        """
        log_info(f"Parsing UNV file: {self.file_path}")

        # Parse XML
        self.xml_root = self._parse_xml()

        # Detect format version
        format_version = self._detect_format_version()
        log_info(f"Detected UNV format version: {format_version}")

        # Extract universe metadata
        name = self._extract_universe_name()
        description = self._extract_universe_description()

        log_info(f"Universe name: {name}")

        # Extract components based on format
        if format_version == 'xml_modern':
            connection = self._parse_connection_modern()
            tables = self._parse_tables_modern()
            joins = self._parse_joins_modern()
            objects = self._parse_classes_modern()
        else:
            # Legacy format
            connection = self._parse_connection_legacy()
            tables = self._parse_tables_legacy()
            joins = self._parse_joins_legacy()
            objects = self._parse_classes_legacy()

        # Build universe model
        self.universe = BoUniverse(
            name=name,
            description=description,
            connection=connection,
            tables=tables,
            joins=joins,
            objects=objects,
            hierarchies=[],  # UNV hierarchies are handled differently
            file_type='unv',
            version=format_version,
        )

        log_info(f"Parsed: {len(tables)} tables, {len(joins)} joins, "
                 f"{len(objects)} objects")

        return self.universe

    def _detect_format_version(self) -> str:
        """
        Detect UNV format version.

        Returns:
            Format version string
        """
        root_tag = self.xml_root.tag.lower()

        # Check for known root elements
        if 'universe' in root_tag:
            # Check for modern structure indicators
            if find_element(self.xml_root, 'dataFoundation') is not None:
                return 'xml_modern'
            elif find_element(self.xml_root, 'classes') is not None:
                return 'xml_classes'
            return 'xml_basic'

        elif 'businessobjects' in root_tag or 'bo' in root_tag:
            return 'xml_bo'

        # Check for specific elements
        if find_element(self.xml_root, 'UNIVERSE') is not None:
            return 'xml_uppercase'

        return 'xml_legacy'

    def _extract_universe_name(self) -> str:
        """Extract universe name."""
        paths = [
            'name', 'Name', 'NAME',
            'universeInfo/name', 'UNIVERSE/NAME',
            'header/name', 'Header/Name',
        ]
        for path in paths:
            elem = find_element(self.xml_root, path)
            if elem is not None and elem.text:
                return self._sanitize_name(elem.text)

        # Try attribute
        name = get_element_attr(self.xml_root, 'name')
        if name:
            return self._sanitize_name(name)

        # Fallback
        if isinstance(self.file_path, str):
            return self._sanitize_name(
                self.file_path.rsplit('/', 1)[-1].rsplit('.', 1)[0]
            )
        return "Universe"

    def _extract_universe_description(self) -> Optional[str]:
        """Extract universe description."""
        paths = ['description', 'Description', 'DESCRIPTION', 'comments', 'Comments']
        for path in paths:
            elem = find_element(self.xml_root, path)
            if elem is not None and elem.text:
                return elem.text.strip()
        return None

    # ==========================================================================
    # Modern Format Parsers
    # ==========================================================================

    def _parse_connection_modern(self) -> Optional[BoConnection]:
        """Parse connection from modern UNV format."""
        conn_elem = find_element(self.xml_root, 'connection')
        if conn_elem is None:
            conn_elem = find_element(self.xml_root, 'Connection')

        if conn_elem is None:
            return None

        return BoConnection(
            name=get_element_attr(conn_elem, 'name', 'Connection'),
            database_type=get_element_text(find_element(conn_elem, 'type')) or 'sqlserver',
            server=get_element_text(find_element(conn_elem, 'server')) or '',
            database=get_element_text(find_element(conn_elem, 'database')) or '',
            schema=get_element_text(find_element(conn_elem, 'schema')),
        )

    def _parse_tables_modern(self) -> list[BoTable]:
        """Parse tables from modern UNV format."""
        tables = []

        for table_elem in find_elements(self.xml_root, 'table'):
            name = get_element_attr(table_elem, 'name')
            if not name:
                name = get_element_text(find_element(table_elem, 'name'))
            if not name:
                continue

            columns = []
            for col_elem in find_elements(table_elem, 'column'):
                col_name = get_element_attr(col_elem, 'name')
                if not col_name:
                    continue
                columns.append(BoColumn(
                    name=self._sanitize_name(col_name),
                    physical_name=get_element_attr(col_elem, 'physicalName', col_name),
                    data_type=self._map_data_type(get_element_attr(col_elem, 'type', 'Character')),
                    source_table=name,
                ))

            tables.append(BoTable(
                name=self._sanitize_name(name),
                physical_name=get_element_attr(table_elem, 'physicalName', name),
                schema=get_element_attr(table_elem, 'schema'),
                columns=columns,
            ))

        return tables

    def _parse_joins_modern(self) -> list[BoJoin]:
        """Parse joins from modern UNV format."""
        joins = []

        for join_elem in find_elements(self.xml_root, 'join'):
            # Parse join definition
            left_ref = get_element_attr(join_elem, 'left', '')
            right_ref = get_element_attr(join_elem, 'right', '')

            if '.' not in left_ref or '.' not in right_ref:
                continue

            left_parts = left_ref.split('.', 1)
            right_parts = right_ref.split('.', 1)

            joins.append(BoJoin(
                name=get_element_attr(join_elem, 'name', f"{left_parts[0]}_{right_parts[0]}"),
                left_table=self._sanitize_name(left_parts[0]),
                left_column=self._sanitize_name(left_parts[1]),
                right_table=self._sanitize_name(right_parts[0]),
                right_column=self._sanitize_name(right_parts[1]),
                cardinality=self._map_cardinality(
                    get_element_attr(join_elem, 'cardinality', 'N:1')
                ),
            ))

        return joins

    def _parse_classes_modern(self) -> list[BoObject]:
        """Parse classes/objects from modern UNV format."""
        objects = []

        # In UNV, business objects are typically in "classes"
        for class_elem in find_elements(self.xml_root, 'class'):
            class_name = get_element_attr(class_elem, 'name', '')

            # Parse objects within the class
            for obj_elem in find_elements(class_elem, 'object'):
                obj = self._parse_object_element(obj_elem, class_name)
                if obj:
                    objects.append(obj)

            # Also check for dimension/measure tags
            for tag in ['dimension', 'measure', 'detail']:
                for obj_elem in find_elements(class_elem, tag):
                    obj = self._parse_object_element(obj_elem, class_name)
                    if obj:
                        objects.append(obj)

        return objects

    def _parse_object_element(
        self,
        obj_elem: ET.Element,
        folder_path: str,
    ) -> Optional[BoObject]:
        """Parse a single object element."""
        name = get_element_attr(obj_elem, 'name')
        if not name:
            name = get_element_text(find_element(obj_elem, 'name'))
        if not name:
            return None

        # Determine object type
        obj_type = obj_elem.tag.lower()
        if obj_type == 'object':
            qualification = get_element_attr(obj_elem, 'qualification', 'dimension')
            obj_type = qualification.lower()

        expression = (
            get_element_text(find_element(obj_elem, 'select')) or
            get_element_text(find_element(obj_elem, 'expression')) or
            get_element_attr(obj_elem, 'select') or
            ''
        )

        data_type = (
            get_element_attr(obj_elem, 'type') or
            get_element_text(find_element(obj_elem, 'type')) or
            'Character'
        )

        return BoObject(
            name=self._sanitize_name(name),
            expression=expression,
            data_type=self._map_data_type(data_type),
            object_type=obj_type if obj_type in ['dimension', 'measure', 'detail'] else 'dimension',
            folder_path=folder_path if folder_path else None,
            description=get_element_text(find_element(obj_elem, 'description')),
        )

    # ==========================================================================
    # Legacy Format Parsers
    # ==========================================================================

    def _parse_connection_legacy(self) -> Optional[BoConnection]:
        """Parse connection from legacy UNV format."""
        # Legacy format may have connection info in various locations
        conn_elem = (
            find_element(self.xml_root, 'CONNECTION') or
            find_element(self.xml_root, 'Connection') or
            find_element(self.xml_root, 'DataSource')
        )

        if conn_elem is None:
            log_warning("No connection information found in legacy UNV")
            return BoConnection(
                name="DefaultConnection",
                database_type="sqlserver",
                server="",
                database="",
            )

        # Try various attribute/element patterns
        return BoConnection(
            name=get_element_attr(conn_elem, 'NAME', 'Connection'),
            database_type=(
                get_element_text(find_element(conn_elem, 'TYPE')) or
                get_element_attr(conn_elem, 'TYPE', 'sqlserver')
            ).lower(),
            server=get_element_text(find_element(conn_elem, 'SERVER')) or '',
            database=get_element_text(find_element(conn_elem, 'DATABASE')) or '',
        )

    def _parse_tables_legacy(self) -> list[BoTable]:
        """Parse tables from legacy UNV format."""
        tables = []

        # Try various table container elements
        table_containers = ['TABLES', 'Tables', 'TABLE_LIST']
        table_elements = []

        for container in table_containers:
            container_elem = find_element(self.xml_root, container)
            if container_elem is not None:
                table_elements.extend(container_elem)
                break

        # Also try direct table elements
        for tag in ['TABLE', 'Table', 'TBL']:
            table_elements.extend(find_elements(self.xml_root, tag))

        for table_elem in table_elements:
            name = (
                get_element_attr(table_elem, 'NAME') or
                get_element_attr(table_elem, 'name') or
                get_element_text(find_element(table_elem, 'NAME'))
            )
            if not name:
                continue

            # Parse columns
            columns = []
            for col_tag in ['COLUMN', 'Column', 'COL']:
                for col_elem in find_elements(table_elem, col_tag):
                    col_name = (
                        get_element_attr(col_elem, 'NAME') or
                        get_element_attr(col_elem, 'name')
                    )
                    if col_name:
                        columns.append(BoColumn(
                            name=self._sanitize_name(col_name),
                            physical_name=col_name,
                            data_type=self._map_data_type(
                                get_element_attr(col_elem, 'TYPE', 'Character')
                            ),
                            source_table=name,
                        ))

            tables.append(BoTable(
                name=self._sanitize_name(name),
                physical_name=name,
                columns=columns,
            ))

        return tables

    def _parse_joins_legacy(self) -> list[BoJoin]:
        """Parse joins from legacy UNV format."""
        joins = []

        for join_tag in ['JOIN', 'Join', 'LINK']:
            for join_elem in find_elements(self.xml_root, join_tag):
                # Legacy joins often have expression-based definitions
                expression = (
                    get_element_text(find_element(join_elem, 'EXPRESSION')) or
                    get_element_attr(join_elem, 'EXPRESSION') or
                    ''
                )

                # Try to parse TABLE1.COL1 = TABLE2.COL2 format
                if '=' in expression:
                    parts = expression.split('=')
                    if len(parts) == 2:
                        left = parts[0].strip()
                        right = parts[1].strip()

                        if '.' in left and '.' in right:
                            left_parts = left.split('.')
                            right_parts = right.split('.')

                            joins.append(BoJoin(
                                name=get_element_attr(join_elem, 'NAME', f"Join_{len(joins)}"),
                                left_table=self._sanitize_name(left_parts[0]),
                                left_column=self._sanitize_name(left_parts[1]),
                                right_table=self._sanitize_name(right_parts[0]),
                                right_column=self._sanitize_name(right_parts[1]),
                                cardinality=self._map_cardinality(
                                    get_element_attr(join_elem, 'CARDINALITY', 'N:1')
                                ),
                            ))

        return joins

    def _parse_classes_legacy(self) -> list[BoObject]:
        """Parse classes/objects from legacy UNV format."""
        objects = []

        for class_tag in ['CLASS', 'Class', 'FOLDER']:
            for class_elem in find_elements(self.xml_root, class_tag):
                class_name = (
                    get_element_attr(class_elem, 'NAME') or
                    get_element_attr(class_elem, 'name') or
                    ''
                )

                # Parse objects in class
                for obj_tag in ['OBJECT', 'Object', 'OBJ']:
                    for obj_elem in find_elements(class_elem, obj_tag):
                        name = (
                            get_element_attr(obj_elem, 'NAME') or
                            get_element_attr(obj_elem, 'name')
                        )
                        if not name:
                            continue

                        # Determine type from QUALIFICATION attribute
                        qualification = (
                            get_element_attr(obj_elem, 'QUALIFICATION') or
                            get_element_attr(obj_elem, 'qualification') or
                            'Dimension'
                        ).lower()

                        obj_type = 'dimension'
                        if 'measure' in qualification:
                            obj_type = 'measure'
                        elif 'detail' in qualification:
                            obj_type = 'detail'

                        expression = (
                            get_element_text(find_element(obj_elem, 'SELECT')) or
                            get_element_attr(obj_elem, 'SELECT') or
                            ''
                        )

                        objects.append(BoObject(
                            name=self._sanitize_name(name),
                            expression=expression,
                            data_type=self._map_data_type(
                                get_element_attr(obj_elem, 'TYPE', 'Character')
                            ),
                            object_type=obj_type,
                            folder_path=class_name if class_name else None,
                            description=get_element_text(
                                find_element(obj_elem, 'DESCRIPTION')
                            ),
                        ))

        return objects
