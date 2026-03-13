"""
DFX Parser for SAP BO Migrator.

Parses DFX files (Data Foundation Layer) created with SAP Information Design Tool (IDT).
DFX files contain the physical data layer: tables, columns, joins, and connection information.
"""

import io
import urllib.parse
import zipfile
from typing import Optional, Tuple
from xml.etree import ElementTree as ET

from ..common.log_utils import log_info, log_debug, log_warning
from ..common.xml_helpers import (
    get_element_text,
    get_element_attr,
    find_elements,
    find_element,
    parse_xml_string,
)
from ..models import (
    BoConnection,
    BoTable,
    BoColumn,
    BoJoin,
)


class DfxParser:
    """
    Parser for DFX files (Data Foundation Layer).

    DFX files are ZIP archives containing XML definitions of the physical
    data layer including tables, columns, and joins. These are created
    using SAP Information Design Tool (IDT).
    """

    def __init__(self, file_path: str, config: Optional[dict] = None):
        """
        Initialize the DFX parser.

        Args:
            file_path: Path to the DFX file
            config: Optional configuration dictionary
        """
        self.file_path = file_path
        self.config = config or {}
        self.xml_root: Optional[ET.Element] = None
        self.warnings: list[str] = []
        self.errors: list[str] = []

        # Store parsed data
        self.name: str = ""
        self.description: str = ""
        self.connection: Optional[BoConnection] = None
        self.tables: list[BoTable] = []
        self.joins: list[BoJoin] = []

        # Column lookup by ID for resolving references
        self._column_lookup: dict[str, Tuple[str, str]] = {}  # id -> (table_name, column_name)
        self._table_lookup: dict[str, str] = {}  # id -> table_name

    def parse(self) -> Tuple[list[BoTable], list[BoJoin], Optional[BoConnection]]:
        """
        Parse DFX file and return data foundation components.

        Returns:
            Tuple of (tables, joins, connection)
        """
        log_info(f"Parsing DFX file: {self.file_path}")

        # Extract XML from ZIP archive
        xml_content = self._extract_xml_from_archive()

        # Parse XML
        self.xml_root = parse_xml_string(xml_content, remove_namespaces=True)

        # Extract metadata
        self.name = self._extract_name()
        self.description = get_element_attr(self.xml_root, 'description', '')

        log_info(f"Data Foundation name: {self.name}")

        # Parse components
        self.connection = self._parse_connection()
        self.tables = self._parse_tables()
        self.joins = self._parse_joins()

        log_info(f"Parsed DFX: {len(self.tables)} tables, {len(self.joins)} joins")

        return self.tables, self.joins, self.connection

    def _extract_xml_from_archive(self) -> bytes:
        """
        Extract the main XML content from the DFX ZIP archive.

        Returns:
            XML content as bytes
        """
        log_debug("Extracting XML from DFX archive")

        with open(self.file_path, 'rb') as f:
            content = f.read()

        # Verify it's a ZIP file
        if content[:4] != b'PK\x03\x04':
            raise ValueError(f"Invalid DFX file format: {self.file_path}")

        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            # List all files in archive
            files = zf.namelist()
            log_debug(f"Files in archive: {files}")

            # Find the main DFX XML file (URL-encoded name ending with .dfx)
            dfx_files = [f for f in files if f.endswith('.dfx') and not f.endswith('.deps')]

            if not dfx_files:
                raise ValueError("No DFX XML file found in archive")

            # Use the first matching file
            target_file = dfx_files[0]
            log_info(f"Extracting: {target_file}")

            return zf.read(target_file)

    def _extract_name(self) -> str:
        """Extract the data foundation name."""
        # Try businessName attribute first
        name = get_element_attr(self.xml_root, 'businessName', '')
        if name:
            return name

        # Try identifier
        name = get_element_attr(self.xml_root, 'identifier', '')
        if name:
            return self._sanitize_name(name)

        # Fallback to file name
        return self.file_path.rsplit('/', 1)[-1].rsplit('.', 1)[0]

    def _parse_connection(self) -> Optional[BoConnection]:
        """
        Parse connection information from data source.

        Returns:
            BoConnection object or None
        """
        log_debug("Parsing connection information")

        # Find dataSource element
        ds_elem = find_element(self.xml_root, 'dataSource')
        if ds_elem is None:
            self._add_warning("No data source found in DFX")
            return None

        # Extract connection details from dataSource attributes
        name = get_element_attr(ds_elem, 'businessName', 'DefaultConnection')

        # Try to get database info from qualifier/owner attributes in tables
        database = ""
        schema = ""

        # Look at first table for database/schema info
        first_table = find_element(self.xml_root, 'tables')
        if first_table is not None:
            database = get_element_attr(first_table, 'qualifier', '')
            schema = get_element_attr(first_table, 'owner', '')

        # Determine database type from connection or default to SQL Server
        db_type = 'sqlserver'

        return BoConnection(
            name=name,
            database_type=db_type,
            server='',  # Not available in DFX
            database=database,
            schema=schema,
        )

    def _parse_tables(self) -> list[BoTable]:
        """
        Parse all tables from the data foundation.

        Returns:
            List of BoTable objects
        """
        log_debug("Parsing tables")
        tables = []

        # Find all table elements (SQLTable type)
        for table_elem in self.xml_root.findall('.//tables'):
            table = self._parse_table(table_elem)
            if table:
                tables.append(table)
                # Store lookup for join resolution
                table_id = get_element_attr(table_elem, 'id', '')
                if table_id:
                    self._table_lookup[table_id] = table.name

        log_info(f"Found {len(tables)} tables")
        return tables

    def _parse_table(self, table_elem: ET.Element) -> Optional[BoTable]:
        """
        Parse a single table element.

        Args:
            table_elem: XML element for the table

        Returns:
            BoTable object or None
        """
        # Get table name
        name = get_element_attr(table_elem, 'businessName', '')
        if not name:
            return None

        # Get physical details
        physical_name = name  # In DFX, businessName is typically the physical name
        schema = get_element_attr(table_elem, 'owner', '')
        qualifier = get_element_attr(table_elem, 'qualifier', '')
        table_type = get_element_attr(table_elem, 'type', 'TABLE')

        # Determine if derived table
        is_derived = table_type.upper() == 'DERIVED'
        sql_expression = None
        if is_derived:
            sql_elem = find_element(table_elem, 'sql')
            if sql_elem is not None:
                sql_expression = get_element_text(sql_elem)

        # Parse columns
        columns = []
        table_id = get_element_attr(table_elem, 'id', '')

        for col_elem in table_elem.findall('Columns'):
            column = self._parse_column(col_elem, name)
            if column:
                columns.append(column)
                # Store lookup for join resolution
                col_id = get_element_attr(col_elem, 'id', '')
                if col_id:
                    self._column_lookup[col_id] = (name, column.name)

        return BoTable(
            name=self._sanitize_name(name),
            physical_name=physical_name,
            schema=schema,
            columns=columns,
            is_derived=is_derived,
            sql_expression=sql_expression,
        )

    def _parse_column(self, col_elem: ET.Element, table_name: str) -> Optional[BoColumn]:
        """
        Parse a single column element.

        Args:
            col_elem: XML element for the column
            table_name: Parent table name

        Returns:
            BoColumn object or None
        """
        name = get_element_attr(col_elem, 'businessName', '')
        if not name:
            return None

        # Get data type
        data_type = get_element_attr(col_elem, 'dataType', 'String')

        # Get description
        description = get_element_attr(col_elem, 'description', '') or None

        # Check if primary key
        is_key = get_element_attr(col_elem, 'primaryKey', '').lower() == 'true'

        return BoColumn(
            name=self._sanitize_name(name),
            physical_name=name,
            data_type=self._map_data_type(data_type),
            description=description,
            is_key=is_key,
            source_table=table_name,
        )

    def _parse_joins(self) -> list[BoJoin]:
        """
        Parse all joins from the data foundation.

        Returns:
            List of BoJoin objects
        """
        log_debug("Parsing joins")
        joins = []

        # Find all join elements
        for join_elem in self.xml_root.findall('.//joins'):
            join = self._parse_join(join_elem)
            if join:
                joins.append(join)

        log_info(f"Found {len(joins)} joins")
        return joins

    def _parse_join(self, join_elem: ET.Element) -> Optional[BoJoin]:
        """
        Parse a single join element.

        Args:
            join_elem: XML element for the join

        Returns:
            BoJoin object or None
        """
        # Get join name
        name = get_element_attr(join_elem, 'businessName', '')

        # Get cardinality
        cardinality = get_element_attr(join_elem, 'cardinality', 'N:1')

        # Get outer join type
        outer_type = get_element_attr(join_elem, 'outerJoinType', '')
        if outer_type:
            outer_type = outer_type.lower()
        else:
            outer_type = None

        # Parse left and right sides
        # In DFX, joins reference columns via 'leftColumn' and 'rightColumn' elements
        left_col_elem = find_element(join_elem, 'leftColumn')
        right_col_elem = find_element(join_elem, 'rightColumn')

        left_table = ""
        left_column = ""
        right_table = ""
        right_column = ""

        if left_col_elem is not None:
            # Try to resolve via href reference
            href = get_element_attr(left_col_elem, 'href', '')
            if href:
                left_table, left_column = self._resolve_column_ref(href)
            else:
                # Direct reference
                ref_id = get_element_attr(left_col_elem, 'id', '')
                if ref_id in self._column_lookup:
                    left_table, left_column = self._column_lookup[ref_id]

        if right_col_elem is not None:
            href = get_element_attr(right_col_elem, 'href', '')
            if href:
                right_table, right_column = self._resolve_column_ref(href)
            else:
                ref_id = get_element_attr(right_col_elem, 'id', '')
                if ref_id in self._column_lookup:
                    right_table, right_column = self._column_lookup[ref_id]

        # If we couldn't resolve, try parsing the expression
        if not all([left_table, left_column, right_table, right_column]):
            expression = get_element_attr(join_elem, 'expression', '')
            if expression:
                parsed = self._parse_join_expression(expression)
                if parsed:
                    left_table, left_column, right_table, right_column = parsed

        if not all([left_table, left_column, right_table, right_column]):
            self._add_warning(f"Could not parse join: {name}")
            return None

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

    def _resolve_column_ref(self, href: str) -> Tuple[str, str]:
        """
        Resolve a column reference from href.

        Args:
            href: Reference string like "file.dfx#_columnId"

        Returns:
            Tuple of (table_name, column_name)
        """
        # Extract the ID from href
        if '#' in href:
            ref_id = href.split('#')[-1]
            if ref_id in self._column_lookup:
                return self._column_lookup[ref_id]
        return ("", "")

    def _parse_join_expression(self, expression: str) -> Optional[Tuple[str, str, str, str]]:
        """
        Parse a join expression like "DB.schema.Table1.Col1 = DB.schema.Table2.Col2"

        Args:
            expression: Join expression string

        Returns:
            Tuple of (left_table, left_column, right_table, right_column) or None
        """
        # Simple pattern: table1.column1 = table2.column2
        import re
        pattern = r'([^=\s]+)\.([^=\s]+)\s*=\s*([^=\s]+)\.([^=\s]+)'
        match = re.search(pattern, expression)

        if match:
            # Extract table.column from potentially qualified names
            left_parts = match.group(1).split('.')
            left_col = match.group(2)
            right_parts = match.group(3).split('.')
            right_col = match.group(4)

            left_table = left_parts[-1]  # Take last part as table name
            right_table = right_parts[-1]

            return (left_table, left_col, right_table, right_col)

        return None

    def _sanitize_name(self, name: str, max_length: int = 128) -> str:
        """Sanitize a name for Power BI compatibility."""
        if not name:
            return "Unnamed"

        import re

        # Remove invalid characters
        invalid_chars = set('[]{}"\'\n\r\t')
        sanitized = ''.join(c if c not in invalid_chars else '_' for c in name)

        # Replace multiple underscores
        sanitized = re.sub(r'_+', '_', sanitized)
        sanitized = sanitized.strip('_')

        # Truncate if needed
        if len(sanitized) > max_length:
            sanitized = sanitized[:max_length]

        return sanitized or "Unnamed"

    def _map_data_type(self, bo_type: str) -> str:
        """Map SAP BO data type to internal type string."""
        type_lower = bo_type.lower() if bo_type else 'string'

        mapping = {
            'character': 'string',
            'char': 'string',
            'varchar': 'string',
            'nvarchar': 'string',
            'text': 'string',
            'string': 'string',
            'numeric': 'double',
            'number': 'double',
            'decimal': 'decimal',
            'real': 'double',
            'float': 'double',
            'double': 'double',
            'integer': 'int64',
            'int': 'int64',
            'bigint': 'int64',
            'smallint': 'int64',
            'date': 'date',
            'datetime': 'datetime',
            'timestamp': 'datetime',
            'time': 'time',
            'boolean': 'boolean',
            'bool': 'boolean',
            'bit': 'boolean',
        }

        return mapping.get(type_lower, 'string')

    def _map_cardinality(self, bo_cardinality: str) -> str:
        """Map SAP BO cardinality to standard format."""
        cardinality_upper = bo_cardinality.upper() if bo_cardinality else 'N:1'

        mapping = {
            '1:1': '1:1',
            '1:N': '1:N',
            'N:1': 'N:1',
            'N:N': 'N:N',
            '1-1': '1:1',
            '1-N': '1:N',
            'N-1': 'N:1',
            'N-N': 'N:N',
            'ONE_TO_ONE': '1:1',
            'ONE_TO_MANY': '1:N',
            'MANY_TO_ONE': 'N:1',
            'MANY_TO_MANY': 'N:N',
        }

        return mapping.get(cardinality_upper, 'N:1')

    def _add_warning(self, message: str, source: Optional[str] = None) -> None:
        """Add a warning message."""
        full_message = f"[{source}] {message}" if source else message
        self.warnings.append(full_message)
        log_warning(full_message)

    def get_warnings(self) -> list[str]:
        """Get all warnings generated during parsing."""
        return self.warnings.copy()

    def get_errors(self) -> list[str]:
        """Get all errors generated during parsing."""
        return self.errors.copy()

    def get_column_lookup(self) -> dict[str, Tuple[str, str]]:
        """Get the column lookup dictionary for cross-file reference resolution."""
        return self._column_lookup.copy()

    def get_table_lookup(self) -> dict[str, str]:
        """Get the table lookup dictionary for cross-file reference resolution."""
        return self._table_lookup.copy()
