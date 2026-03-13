"""
XML parsing utilities for SAP BO Migrator.

Provides safe XML parsing with encoding handling and helper functions.
"""

import io
import re
from pathlib import Path
from typing import Optional, Union, Iterator
from xml.etree import ElementTree as ET

# Try to use defusedxml for security if available
try:
    import defusedxml.ElementTree as DefusedET
    SAFE_PARSER = DefusedET
except ImportError:
    SAFE_PARSER = ET

# Try to use lxml for better performance if available
try:
    from lxml import etree as LxmlET
    HAS_LXML = True
except ImportError:
    HAS_LXML = False


def detect_encoding(content: bytes) -> str:
    """
    Detect XML encoding from content.

    Args:
        content: Raw bytes content

    Returns:
        Detected encoding string (default: 'utf-8')
    """
    # Check for BOM
    if content.startswith(b'\xef\xbb\xbf'):
        return 'utf-8-sig'
    if content.startswith(b'\xff\xfe'):
        return 'utf-16-le'
    if content.startswith(b'\xfe\xff'):
        return 'utf-16-be'

    # Try to find encoding declaration in XML header
    header = content[:200].decode('ascii', errors='ignore')
    match = re.search(r'encoding=["\']([^"\']+)["\']', header)
    if match:
        return match.group(1)

    return 'utf-8'


def parse_xml_file(
    file_path: Union[str, Path],
    remove_namespaces: bool = True,
) -> ET.Element:
    """
    Parse an XML file safely.

    Args:
        file_path: Path to the XML file
        remove_namespaces: Whether to remove XML namespaces

    Returns:
        Root element of parsed XML

    Raises:
        FileNotFoundError: If file doesn't exist
        ET.ParseError: If XML parsing fails
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"XML file not found: {file_path}")

    content = path.read_bytes()
    return parse_xml_string(content, remove_namespaces=remove_namespaces)


def parse_xml_string(
    content: Union[str, bytes],
    remove_namespaces: bool = True,
) -> ET.Element:
    """
    Parse XML from string or bytes.

    Args:
        content: XML content as string or bytes
        remove_namespaces: Whether to remove XML namespaces

    Returns:
        Root element of parsed XML
    """
    # Convert to bytes if string
    if isinstance(content, str):
        content = content.encode('utf-8')

    # Detect and handle encoding
    encoding = detect_encoding(content)

    # Remove BOM if present
    if content.startswith(b'\xef\xbb\xbf'):
        content = content[3:]
    elif content.startswith(b'\xff\xfe') or content.startswith(b'\xfe\xff'):
        content = content[2:]

    # Parse XML
    try:
        tree = SAFE_PARSER.parse(io.BytesIO(content))
        root = tree.getroot()
    except ET.ParseError:
        # Try with lxml if available for better error recovery
        if HAS_LXML:
            parser = LxmlET.XMLParser(recover=True, encoding=encoding)
            root = LxmlET.fromstring(content, parser=parser)
            # Convert lxml element to standard ElementTree
            root = ET.fromstring(LxmlET.tostring(root))
        else:
            raise

    # Remove namespaces if requested
    if remove_namespaces:
        root = strip_namespaces(root)

    return root


def strip_namespaces(root: ET.Element) -> ET.Element:
    """
    Remove all namespaces from an XML tree.

    Args:
        root: Root element

    Returns:
        Root element with namespaces removed
    """
    for elem in root.iter():
        # Remove namespace from tag
        if '}' in elem.tag:
            elem.tag = elem.tag.split('}', 1)[1]
        # Remove namespace from attributes
        attribs_to_remove = []
        attribs_to_add = {}
        for attr_name, attr_value in elem.attrib.items():
            if '}' in attr_name:
                new_name = attr_name.split('}', 1)[1]
                attribs_to_remove.append(attr_name)
                attribs_to_add[new_name] = attr_value
        for attr_name in attribs_to_remove:
            del elem.attrib[attr_name]
        elem.attrib.update(attribs_to_add)
    return root


def get_element_text(
    element: Optional[ET.Element],
    default: str = "",
) -> str:
    """
    Safely get text content from an element.

    Args:
        element: XML element (may be None)
        default: Default value if element is None or has no text

    Returns:
        Element text or default
    """
    if element is None:
        return default
    return (element.text or default).strip()


def get_element_attr(
    element: Optional[ET.Element],
    attr_name: str,
    default: str = "",
) -> str:
    """
    Safely get attribute value from an element.

    Args:
        element: XML element (may be None)
        attr_name: Attribute name
        default: Default value if attribute not found

    Returns:
        Attribute value or default
    """
    if element is None:
        return default
    return element.get(attr_name, default)


def find_elements(
    root: ET.Element,
    path: str,
) -> Iterator[ET.Element]:
    """
    Find all elements matching a path.

    Supports both simple tag names and XPath-like paths.

    Args:
        root: Root element to search from
        path: Element path (e.g., 'table' or 'tables/table')

    Yields:
        Matching elements
    """
    # Handle simple tag name
    if '/' not in path and '[' not in path:
        yield from root.iter(path)
    else:
        # Use findall for XPath-like paths
        yield from root.findall(f".//{path}")


def find_element(
    root: ET.Element,
    path: str,
) -> Optional[ET.Element]:
    """
    Find first element matching a path.

    Args:
        root: Root element to search from
        path: Element path

    Returns:
        First matching element or None
    """
    for elem in find_elements(root, path):
        return elem
    return None


def get_nested_text(
    root: ET.Element,
    path: str,
    default: str = "",
) -> str:
    """
    Get text from a nested element by path.

    Args:
        root: Root element
        path: Path to nested element
        default: Default value if not found

    Returns:
        Text content or default
    """
    elem = find_element(root, path)
    return get_element_text(elem, default)
