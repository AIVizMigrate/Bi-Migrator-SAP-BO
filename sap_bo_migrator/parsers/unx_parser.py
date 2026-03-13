"""
UNX Parser for SAP BO Migrator.

Parses UNX files created with SAP Information Design Tool (IDT).
"""

from typing import Optional
from xml.etree import ElementTree as ET

from ..common.log_utils import log_info, log_debug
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
    BoFilter,
)
from .base_parser import BaseUniverseParser


class UnxParser(BaseUniverseParser):
    """
    Parser for UNX files (Information Design Tool format).

    UNX files are XML-based universe definitions from SAP BI 4.x
    created using the Information Design Tool.
    """

    def parse(self) -> BoUniverse:
        """
        Parse UNX file and return universe model.

        Returns:
            Parsed BoUniverse model
        """
        log_info(f"Parsing UNX file: {self.file_path}")

        # Parse XML
        self.xml_root = self._parse_xml()

        # Extract universe metadata
        name = self._extract_universe_name()
        description = self._extract_universe_description()

        log_info(f"Universe name: {name}")

        # Extract components
        connection = self._parse_connection()
        tables, joins = self._parse_data_foundation()
        objects = self._parse_business_layer()
        hierarchies = self._parse_hierarchies()
        filters = self._parse_filters()

        # Build universe model
        self.universe = BoUniverse(
            name=name,
            description=description,
            connection=connection,
            tables=tables,
            joins=joins,
            objects=objects,
            hierarchies=hierarchies,
            filters=filters,
            file_type='unx',
            version=self._extract_version(),
            created_by=self._extract_created_by(),
            modified_date=self._extract_modified_date(),
        )

        log_info(f"Parsed: {len(tables)} tables, {len(joins)} joins, "
                 f"{len(objects)} objects, {len(hierarchies)} hierarchies")

        return self.universe

    def _extract_universe_name(self) -> str:
        """Extract universe name from header."""
        # Try multiple possible paths
        paths = [
            'header/name',
            'name',
            'metadata/name',
            'universeInfo/name',
        ]
        for path in paths:
            elem = find_element(self.xml_root, path)
            if elem is not None and elem.text:
                return self._sanitize_name(elem.text)

        # Fallback to file name
        if isinstance(self.file_path, str):
            return self._sanitize_name(self.file_path.rsplit('/', 1)[-1].rsplit('.', 1)[0])
        return "Universe"

    def _extract_universe_description(self) -> Optional[str]:
        """Extract universe description."""
        paths = ['header/description', 'description', 'metadata/description']
        for path in paths:
            elem = find_element(self.xml_root, path)
            if elem is not None and elem.text:
                return elem.text.strip()
        return None

    def _extract_version(self) -> Optional[str]:
        """Extract universe version."""
        return get_element_attr(self.xml_root, 'version')

    def _extract_created_by(self) -> Optional[str]:
        """Extract creator information."""
        elem = find_element(self.xml_root, 'header/createdBy')
        if elem is None:
            elem = find_element(self.xml_root, 'createdBy')
        return get_element_text(elem) or None

    def _extract_modified_date(self) -> Optional[str]:
        """Extract last modified date."""
        elem = find_element(self.xml_root, 'header/modifiedDate')
        if elem is None:
            elem = find_element(self.xml_root, 'lastModified')
        return get_element_text(elem) or None

    def _parse_connection(self) -> Optional[BoConnection]:
        """
        Parse connection information from data foundation.

        Returns:
            BoConnection object or None
        """
        log_debug("Parsing connection information")

        # Find connection element
        conn_elem = find_element(self.xml_root, 'connections/connection')
        if conn_elem is None:
            conn_elem = find_element(self.xml_root, 'dataFoundation/connection')
        if conn_elem is None:
            conn_elem = find_element(self.xml_root, 'connection')

        if conn_elem is None:
            self._add_warning("No connection information found")
            return None

        # Extract connection details
        name = get_element_attr(conn_elem, 'name', 'DefaultConnection')
        db_type = (
            get_element_attr(conn_elem, 'type') or
            get_element_text(find_element(conn_elem, 'driver')) or
            get_element_text(find_element(conn_elem, 'databaseType')) or
            'sqlserver'
        )
        server = (
            get_element_text(find_element(conn_elem, 'server')) or
            get_element_text(find_element(conn_elem, 'host')) or
            ''
        )
        database = (
            get_element_text(find_element(conn_elem, 'database')) or
            get_element_text(find_element(conn_elem, 'catalog')) or
            ''
        )
        schema = get_element_text(find_element(conn_elem, 'schema'))

        return BoConnection(
            name=name,
            database_type=db_type.lower(),
            server=server,
            database=database,
            schema=schema,
        )

    def _parse_data_foundation(self) -> tuple[list[BoTable], list[BoJoin]]:
        """
        Parse data foundation (tables and joins).

        Returns:
            Tuple of (tables, joins)
        """
        log_debug("Parsing data foundation")
        tables = []
        joins = []

        # Find data foundation element
        df_elem = find_element(self.xml_root, 'dataFoundation')
        if df_elem is None:
            df_elem = self.xml_root

        # Parse tables
        tables_elem = find_element(df_elem, 'tables')
        if tables_elem is not None:
            for table_elem in tables_elem.findall('table'):
                table = self._parse_table(table_elem)
                if table:
                    tables.append(table)

        # Also check for individual table elements
        for table_elem in find_elements(df_elem, 'table'):
            if table_elem.getparent() is not None and table_elem.getparent().tag == 'tables':
                continue  # Already processed
            table = self._parse_table(table_elem)
            if table and not any(t.name == table.name for t in tables):
                tables.append(table)

        # Parse derived tables
        for derived_elem in find_elements(df_elem, 'derivedTable'):
            table = self._parse_derived_table(derived_elem)
            if table:
                tables.append(table)

        # Parse joins
        joins_elem = find_element(df_elem, 'joins')
        if joins_elem is not None:
            for join_elem in joins_elem.findall('join'):
                join = self._parse_join(join_elem)
                if join:
                    joins.append(join)

        log_info(f"Found {len(tables)} tables and {len(joins)} joins")
        return tables, joins

    def _parse_table(self, table_elem: ET.Element) -> Optional[BoTable]:
        """
        Parse a single table element.

        Args:
            table_elem: XML element for the table

        Returns:
            BoTable object or None
        """
        name = get_element_attr(table_elem, 'name')
        if not name:
            name = get_element_text(find_element(table_elem, 'name'))
        if not name:
            return None

        physical_name = (
            get_element_attr(table_elem, 'physicalName') or
            get_element_text(find_element(table_elem, 'physicalName')) or
            name
        )
        schema = get_element_attr(table_elem, 'schema')

        # Parse columns
        columns = []
        columns_elem = find_element(table_elem, 'columns')
        if columns_elem is not None:
            for col_elem in columns_elem.findall('column'):
                column = self._parse_column(col_elem, name)
                if column:
                    columns.append(column)

        # Also check for direct column children
        for col_elem in table_elem.findall('column'):
            column = self._parse_column(col_elem, name)
            if column and not any(c.name == column.name for c in columns):
                columns.append(column)

        return BoTable(
            name=self._sanitize_name(name),
            physical_name=physical_name,
            schema=schema,
            columns=columns,
            is_derived=False,
        )

    def _parse_column(
        self,
        col_elem: ET.Element,
        table_name: str,
    ) -> Optional[BoColumn]:
        """
        Parse a single column element.

        Args:
            col_elem: XML element for the column
            table_name: Parent table name

        Returns:
            BoColumn object or None
        """
        name = get_element_attr(col_elem, 'name')
        if not name:
            name = get_element_text(find_element(col_elem, 'name'))
        if not name:
            return None

        physical_name = (
            get_element_attr(col_elem, 'physicalName') or
            get_element_text(find_element(col_elem, 'physicalName')) or
            name
        )
        data_type = (
            get_element_attr(col_elem, 'datatype') or
            get_element_attr(col_elem, 'dataType') or
            get_element_text(find_element(col_elem, 'datatype')) or
            'Character'
        )
        is_key = (
            get_element_attr(col_elem, 'key', '').lower() == 'true' or
            get_element_attr(col_elem, 'primaryKey', '').lower() == 'true'
        )

        return BoColumn(
            name=self._sanitize_name(name),
            physical_name=physical_name,
            data_type=self._map_data_type(data_type),
            is_key=is_key,
            source_table=table_name,
        )

    def _parse_derived_table(self, derived_elem: ET.Element) -> Optional[BoTable]:
        """
        Parse a derived table element.

        Args:
            derived_elem: XML element for the derived table

        Returns:
            BoTable object or None
        """
        name = get_element_attr(derived_elem, 'name')
        if not name:
            name = get_element_text(find_element(derived_elem, 'name'))
        if not name:
            return None

        sql = (
            get_element_text(find_element(derived_elem, 'sql')) or
            get_element_text(find_element(derived_elem, 'expression')) or
            get_element_text(derived_elem)
        )

        # Parse columns if present
        columns = []
        for col_elem in find_elements(derived_elem, 'column'):
            column = self._parse_column(col_elem, name)
            if column:
                columns.append(column)

        return BoTable(
            name=self._sanitize_name(name),
            physical_name=name,
            columns=columns,
            is_derived=True,
            sql_expression=sql,
        )

    def _parse_join(self, join_elem: ET.Element) -> Optional[BoJoin]:
        """
        Parse a single join element.

        Args:
            join_elem: XML element for the join

        Returns:
            BoJoin object or None
        """
        name = get_element_attr(join_elem, 'name', '')

        # Try to get left/right from attributes or child elements
        left_elem = find_element(join_elem, 'left')
        right_elem = find_element(join_elem, 'right')

        if left_elem is not None and right_elem is not None:
            left_table = get_element_attr(left_elem, 'table')
            left_column = get_element_attr(left_elem, 'column')
            right_table = get_element_attr(right_elem, 'table')
            right_column = get_element_attr(right_elem, 'column')
        else:
            # Try attribute-based format: left="TABLE.COLUMN"
            left_ref = get_element_attr(join_elem, 'left', '')
            right_ref = get_element_attr(join_elem, 'right', '')

            if '.' in left_ref and '.' in right_ref:
                left_parts = left_ref.split('.', 1)
                right_parts = right_ref.split('.', 1)
                left_table, left_column = left_parts[0], left_parts[1]
                right_table, right_column = right_parts[0], right_parts[1]
            else:
                self._add_warning(f"Could not parse join: {name}", "Join")
                return None

        if not all([left_table, left_column, right_table, right_column]):
            self._add_warning(f"Incomplete join definition: {name}", "Join")
            return None

        cardinality = (
            get_element_attr(join_elem, 'cardinality') or
            get_element_text(find_element(join_elem, 'cardinality')) or
            'N:1'
        )

        outer_type = get_element_attr(join_elem, 'outerJoin')

        if not name:
            name = f"{left_table}_{right_table}"

        return BoJoin(
            name=name,
            left_table=self._sanitize_name(left_table),
            left_column=self._sanitize_name(left_column),
            right_table=self._sanitize_name(right_table),
            right_column=self._sanitize_name(right_column),
            cardinality=self._map_cardinality(cardinality),
            outer_join_type=outer_type,
        )

    def _parse_business_layer(self) -> list[BoObject]:
        """
        Parse business layer objects.

        Returns:
            List of BoObject instances
        """
        log_debug("Parsing business layer")
        objects = []

        # Find business layer element
        bl_elem = find_element(self.xml_root, 'businessLayer')
        if bl_elem is None:
            bl_elem = self.xml_root

        # Parse folders recursively
        for folder_elem in find_elements(bl_elem, 'folder'):
            folder_objects = self._parse_folder(folder_elem, "")
            objects.extend(folder_objects)

        # Parse root-level objects
        for obj_elem in bl_elem.findall('dimension'):
            obj = self._parse_object(obj_elem, "")
            if obj:
                objects.append(obj)

        for obj_elem in bl_elem.findall('measure'):
            obj = self._parse_object(obj_elem, "")
            if obj:
                objects.append(obj)

        log_info(f"Found {len(objects)} business objects")
        return objects

    def _parse_folder(
        self,
        folder_elem: ET.Element,
        parent_path: str,
    ) -> list[BoObject]:
        """
        Parse a folder and its contents recursively.

        Args:
            folder_elem: XML element for the folder
            parent_path: Parent folder path

        Returns:
            List of BoObject instances
        """
        objects = []

        folder_name = get_element_attr(folder_elem, 'name', 'Folder')
        current_path = f"{parent_path}/{folder_name}" if parent_path else folder_name

        # Parse objects in this folder
        for tag in ['dimension', 'measure', 'detail', 'filter', 'attribute', 'object']:
            for obj_elem in folder_elem.findall(tag):
                obj = self._parse_object(obj_elem, current_path)
                if obj:
                    objects.append(obj)

        # Parse nested folders
        for nested_folder in folder_elem.findall('folder'):
            nested_objects = self._parse_folder(nested_folder, current_path)
            objects.extend(nested_objects)

        return objects

    def _parse_object(
        self,
        obj_elem: ET.Element,
        folder_path: str,
    ) -> Optional[BoObject]:
        """
        Parse a single business object.

        Args:
            obj_elem: XML element for the object
            folder_path: Folder path for display folder

        Returns:
            BoObject instance or None
        """
        name = get_element_attr(obj_elem, 'name')
        if not name:
            name = get_element_text(find_element(obj_elem, 'name'))
        if not name:
            return None

        # Determine object type from element tag or type attribute
        obj_type = obj_elem.tag.lower()
        if obj_type not in ['dimension', 'measure', 'detail', 'filter']:
            obj_type = get_element_attr(obj_elem, 'type', 'dimension').lower()

        # Get expression
        expression = (
            get_element_text(find_element(obj_elem, 'expression')) or
            get_element_attr(obj_elem, 'expression') or
            ''
        )

        # Get data type
        data_type = (
            get_element_attr(obj_elem, 'datatype') or
            get_element_text(find_element(obj_elem, 'datatype')) or
            'Character'
        )

        # Get aggregation for measures
        aggregation = None
        if obj_type == 'measure':
            aggregation = (
                get_element_attr(obj_elem, 'aggregation') or
                get_element_text(find_element(obj_elem, 'aggregation')) or
                'sum'
            )

        # Get description
        description = get_element_text(find_element(obj_elem, 'description'))

        # Get format string
        format_string = (
            get_element_attr(obj_elem, 'formatString') or
            get_element_text(find_element(obj_elem, 'formatString'))
        )

        return BoObject(
            name=self._sanitize_name(name),
            expression=expression,
            data_type=self._map_data_type(data_type),
            object_type=obj_type,
            description=description,
            aggregation=aggregation,
            folder_path=folder_path if folder_path else None,
            format_string=format_string,
        )

    def _parse_hierarchies(self) -> list[BoHierarchy]:
        """
        Parse hierarchy definitions.

        Returns:
            List of BoHierarchy instances
        """
        hierarchies = []

        for hier_elem in find_elements(self.xml_root, 'hierarchy'):
            name = get_element_attr(hier_elem, 'name')
            if not name:
                continue

            levels = []
            for level_elem in find_elements(hier_elem, 'level'):
                level_name = (
                    get_element_attr(level_elem, 'name') or
                    get_element_attr(level_elem, 'objectRef') or
                    get_element_text(level_elem)
                )
                if level_name:
                    levels.append(level_name)

            if levels:
                hierarchies.append(BoHierarchy(
                    name=self._sanitize_name(name),
                    levels=levels,
                    description=get_element_text(find_element(hier_elem, 'description')),
                ))

        return hierarchies

    def _parse_filters(self) -> list[BoFilter]:
        """
        Parse filter definitions.

        Returns:
            List of BoFilter instances
        """
        filters = []

        for filter_elem in find_elements(self.xml_root, 'filter'):
            name = get_element_attr(filter_elem, 'name')
            if not name:
                continue

            expression = (
                get_element_text(find_element(filter_elem, 'expression')) or
                get_element_attr(filter_elem, 'expression') or
                ''
            )

            is_mandatory = (
                get_element_attr(filter_elem, 'mandatory', '').lower() == 'true'
            )

            filters.append(BoFilter(
                name=self._sanitize_name(name),
                expression=expression,
                description=get_element_text(find_element(filter_elem, 'description')),
                is_mandatory=is_mandatory,
            ))

        return filters
