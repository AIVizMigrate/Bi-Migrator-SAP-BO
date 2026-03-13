"""
BLX Parser for SAP BO Migrator.

Parses BLX files (Business Layer) created with SAP Information Design Tool (IDT).
BLX files contain the semantic layer: dimensions, measures, folders, and business object definitions.
"""

import io
import re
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
    BoObject,
    BoHierarchy,
    BoFilter,
)


class BlxParser:
    """
    Parser for BLX files (Business Layer).

    BLX files are ZIP archives containing XML definitions of the semantic/business
    layer including dimensions, measures, folders, and hierarchies. These are created
    using SAP Information Design Tool (IDT).
    """

    def __init__(self, file_path: str, config: Optional[dict] = None):
        """
        Initialize the BLX parser.

        Args:
            file_path: Path to the BLX file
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
        self.objects: list[BoObject] = []
        self.hierarchies: list[BoHierarchy] = []
        self.filters: list[BoFilter] = []

        # Reference to DFX file (if needed for resolution)
        self.dfx_file: Optional[str] = None

    def parse(self) -> Tuple[list[BoObject], list[BoHierarchy], list[BoFilter], str, str]:
        """
        Parse BLX file and return business layer components.

        Returns:
            Tuple of (objects, hierarchies, filters, name, description)
        """
        log_info(f"Parsing BLX file: {self.file_path}")

        # Extract XML from ZIP archive
        xml_content = self._extract_xml_from_archive()

        # Parse XML
        self.xml_root = parse_xml_string(xml_content, remove_namespaces=True)

        # Extract metadata
        self.name = self._extract_name()
        self.description = get_element_attr(self.xml_root, 'description', '')

        log_info(f"Business Layer name: {self.name}")

        # Extract referenced DFX file
        self._extract_dfx_reference()

        # Parse components
        self.objects = self._parse_business_objects()
        self.hierarchies = self._parse_hierarchies()
        self.filters = self._parse_filters()

        log_info(f"Parsed BLX: {len(self.objects)} objects, "
                 f"{len(self.hierarchies)} hierarchies, {len(self.filters)} filters")

        return self.objects, self.hierarchies, self.filters, self.name, self.description

    def _extract_xml_from_archive(self) -> bytes:
        """
        Extract the main XML content from the BLX ZIP archive.

        Returns:
            XML content as bytes
        """
        log_debug("Extracting XML from BLX archive")

        with open(self.file_path, 'rb') as f:
            content = f.read()

        # Verify it's a ZIP file
        if content[:4] != b'PK\x03\x04':
            raise ValueError(f"Invalid BLX file format: {self.file_path}")

        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            # List all files in archive
            files = zf.namelist()
            log_debug(f"Files in archive: {files}")

            # Find the main BLX XML file (URL-encoded name ending with .blx)
            blx_files = [f for f in files if f.endswith('.blx') and not f.endswith('.deps')]

            if not blx_files:
                raise ValueError("No BLX XML file found in archive")

            # Use the first matching file
            target_file = blx_files[0]
            log_info(f"Extracting: {target_file}")

            return zf.read(target_file)

    def _extract_name(self) -> str:
        """Extract the business layer name."""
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

    def _extract_dfx_reference(self) -> None:
        """Extract reference to the associated DFX file."""
        # Look for href references to .dfx files
        for elem in self.xml_root.iter():
            href = get_element_attr(elem, 'href', '')
            if '.dfx' in href:
                # Extract file name from href like "Adventure%20DFL.dfx#_id"
                dfx_ref = href.split('#')[0]
                if dfx_ref:
                    import urllib.parse
                    self.dfx_file = urllib.parse.unquote(dfx_ref)
                    log_debug(f"Referenced DFX file: {self.dfx_file}")
                    break

    def _parse_business_objects(self) -> list[BoObject]:
        """
        Parse all business objects (dimensions, measures, etc.).

        Returns:
            List of BoObject instances
        """
        log_debug("Parsing business objects")
        objects = []

        # Find root folder
        root_folder = find_element(self.xml_root, 'rootFolder')
        if root_folder is None:
            root_folder = self.xml_root

        # Parse folders recursively
        for item in root_folder.findall('businessItems'):
            item_type = get_element_attr(item, 'type', '')

            if 'Folder' in item_type:
                # This is a folder, parse its contents
                folder_name = get_element_attr(item, 'businessName', '')
                folder_objects = self._parse_folder(item, folder_name)
                objects.extend(folder_objects)
            else:
                # This is a direct business object
                obj = self._parse_business_object(item, "")
                if obj:
                    objects.append(obj)

        log_info(f"Found {len(objects)} business objects")
        return objects

    def _parse_folder(self, folder_elem: ET.Element, folder_path: str) -> list[BoObject]:
        """
        Parse a folder and its contents recursively.

        Args:
            folder_elem: XML element for the folder
            folder_path: Current folder path

        Returns:
            List of BoObject instances
        """
        objects = []

        for item in folder_elem.findall('businessItems'):
            item_type = get_element_attr(item, 'type', '')

            if 'Folder' in item_type:
                # Nested folder
                nested_name = get_element_attr(item, 'businessName', 'Folder')
                nested_path = f"{folder_path}/{nested_name}" if folder_path else nested_name
                nested_objects = self._parse_folder(item, nested_path)
                objects.extend(nested_objects)
            else:
                # Business object
                obj = self._parse_business_object(item, folder_path)
                if obj:
                    objects.append(obj)

        return objects

    def _parse_business_object(self, obj_elem: ET.Element, folder_path: str) -> Optional[BoObject]:
        """
        Parse a single business object (dimension or measure).

        Args:
            obj_elem: XML element for the object
            folder_path: Folder path for display folder

        Returns:
            BoObject instance or None
        """
        # Get name
        name = get_element_attr(obj_elem, 'businessName', '')
        if not name:
            return None

        # Determine object type from xsi:type attribute
        obj_type_attr = get_element_attr(obj_elem, 'type', '')
        obj_type = self._determine_object_type(obj_type_attr)

        # Get data type
        data_type = get_element_attr(obj_elem, 'dataType', 'String')

        # Get expression from bindings
        expression = self._extract_expression(obj_elem)

        # Get description
        description = get_element_attr(obj_elem, 'description', '') or None

        # Get aggregation for measures
        aggregation = None
        if obj_type == 'measure':
            aggregation = self._extract_aggregation(obj_elem)

        # Get format string
        format_string = get_element_attr(obj_elem, 'formatString', '') or None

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

    def _determine_object_type(self, type_attr: str) -> str:
        """
        Determine the object type from the XML type attribute.

        Args:
            type_attr: The xsi:type attribute value

        Returns:
            Object type string: 'dimension', 'measure', 'detail', or 'filter'
        """
        type_lower = type_attr.lower()

        if 'measure' in type_lower:
            return 'measure'
        elif 'dimension' in type_lower:
            return 'dimension'
        elif 'detail' in type_lower:
            return 'detail'
        elif 'filter' in type_lower:
            return 'filter'
        elif 'attribute' in type_lower:
            return 'dimension'  # Attributes are treated as dimensions
        else:
            return 'dimension'  # Default to dimension

    def _extract_expression(self, obj_elem: ET.Element) -> str:
        """
        Extract the SQL expression from an object's bindings.

        Args:
            obj_elem: XML element for the object

        Returns:
            Expression string
        """
        # Look for bindings -> result -> expression
        bindings = find_element(obj_elem, 'bindings')
        if bindings is not None:
            result = find_element(bindings, 'result')
            if result is not None:
                expression = get_element_attr(result, 'expression', '')
                if expression:
                    return expression

        # Try direct expression attribute
        expression = get_element_attr(obj_elem, 'expression', '')
        if expression:
            return expression

        # Try finding expression element
        expr_elem = find_element(obj_elem, 'expression')
        if expr_elem is not None:
            return get_element_text(expr_elem)

        return ""

    def _extract_aggregation(self, obj_elem: ET.Element) -> Optional[str]:
        """
        Extract aggregation function for a measure.

        Args:
            obj_elem: XML element for the measure

        Returns:
            Aggregation function name or None
        """
        # Check result element for groupFunction
        bindings = find_element(obj_elem, 'bindings')
        if bindings is not None:
            result = find_element(bindings, 'result')
            if result is not None:
                # Check if it's an aggregate
                group_func = get_element_attr(result, 'groupFunction', 'false')
                if group_func.lower() == 'true':
                    # Try to extract aggregation from expression
                    expression = get_element_attr(result, 'expression', '')
                    return self._parse_aggregation_from_expression(expression)

        # Check aggregation attribute
        agg = get_element_attr(obj_elem, 'aggregation', '')
        if agg:
            return agg.lower()

        return 'sum'  # Default aggregation for measures

    def _parse_aggregation_from_expression(self, expression: str) -> str:
        """
        Parse aggregation function from an expression.

        Args:
            expression: SQL expression

        Returns:
            Aggregation function name
        """
        expr_lower = expression.lower()

        if expr_lower.startswith('sum(') or 'sum(' in expr_lower:
            return 'sum'
        elif expr_lower.startswith('count(') or 'count(' in expr_lower:
            return 'count'
        elif expr_lower.startswith('avg(') or 'avg(' in expr_lower:
            return 'average'
        elif expr_lower.startswith('min(') or 'min(' in expr_lower:
            return 'min'
        elif expr_lower.startswith('max(') or 'max(' in expr_lower:
            return 'max'
        else:
            return 'sum'  # Default

    def _parse_hierarchies(self) -> list[BoHierarchy]:
        """
        Parse hierarchy definitions.

        Returns:
            List of BoHierarchy instances
        """
        hierarchies = []

        for hier_elem in find_elements(self.xml_root, 'hierarchy'):
            name = get_element_attr(hier_elem, 'businessName', '')
            if not name:
                name = get_element_attr(hier_elem, 'name', '')
            if not name:
                continue

            levels = []
            for level_elem in find_elements(hier_elem, 'level'):
                level_name = (
                    get_element_attr(level_elem, 'businessName', '') or
                    get_element_attr(level_elem, 'name', '') or
                    get_element_attr(level_elem, 'objectRef', '') or
                    get_element_text(level_elem)
                )
                if level_name:
                    levels.append(level_name)

            if levels:
                description = get_element_attr(hier_elem, 'description', '') or None
                hierarchies.append(BoHierarchy(
                    name=self._sanitize_name(name),
                    levels=levels,
                    description=description,
                ))

        return hierarchies

    def _parse_filters(self) -> list[BoFilter]:
        """
        Parse filter/condition definitions.

        Returns:
            List of BoFilter instances
        """
        filters = []

        # Look for filter elements in business objects
        for item in find_elements(self.xml_root, 'businessItems'):
            item_type = get_element_attr(item, 'type', '')
            if 'Filter' in item_type:
                name = get_element_attr(item, 'businessName', '')
                if not name:
                    continue

                expression = self._extract_expression(item)
                description = get_element_attr(item, 'description', '') or None
                is_mandatory = get_element_attr(item, 'mandatory', '').lower() == 'true'

                filters.append(BoFilter(
                    name=self._sanitize_name(name),
                    expression=expression,
                    description=description,
                    is_mandatory=is_mandatory,
                ))

        # Also look for predefined filters
        for filter_elem in find_elements(self.xml_root, 'filter'):
            name = get_element_attr(filter_elem, 'businessName', '')
            if not name:
                name = get_element_attr(filter_elem, 'name', '')
            if not name:
                continue

            expression = (
                get_element_attr(filter_elem, 'expression', '') or
                get_element_text(find_element(filter_elem, 'expression'))
            )
            description = get_element_attr(filter_elem, 'description', '') or None
            is_mandatory = get_element_attr(filter_elem, 'mandatory', '').lower() == 'true'

            filters.append(BoFilter(
                name=self._sanitize_name(name),
                expression=expression,
                description=description,
                is_mandatory=is_mandatory,
            ))

        return filters

    def _sanitize_name(self, name: str, max_length: int = 128) -> str:
        """Sanitize a name for Power BI compatibility."""
        if not name:
            return "Unnamed"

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

    def get_dfx_reference(self) -> Optional[str]:
        """Get the referenced DFX file name if found."""
        return self.dfx_file
