"""
Base Universe Parser for SAP BO Migrator.

Provides common functionality for parsing SAP BO universe files.
"""

import io
import re
import zipfile
from abc import ABC, abstractmethod
from pathlib import Path
from typing import BinaryIO, Optional, Union
from xml.etree import ElementTree as ET

from ..common.log_utils import log_info, log_warning, log_error
from ..common.xml_helpers import parse_xml_file, parse_xml_string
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


class BaseUniverseParser(ABC):
    """
    Base class for SAP BO Universe parsers.

    Provides common functionality for file handling, XML parsing,
    and data extraction.
    """

    # Reserved words that need special handling
    RESERVED_WORDS = {
        'date', 'time', 'year', 'month', 'day', 'hour', 'minute', 'second',
        'table', 'column', 'key', 'value', 'name', 'type', 'index'
    }

    # Characters invalid in Power BI names
    INVALID_CHARS = set('[]{}"\'\n\r\t')

    def __init__(
        self,
        file_path: Union[str, Path, BinaryIO],
        config: Optional[dict] = None,
    ):
        """
        Initialize the parser.

        Args:
            file_path: Path to universe file or file-like object
            config: Optional configuration dictionary
        """
        self.file_path = file_path
        self.config = config or {}
        self.xml_root: Optional[ET.Element] = None
        self.universe: Optional[BoUniverse] = None
        self.warnings: list[str] = []
        self.errors: list[str] = []
        self._raw_content: Optional[bytes] = None

    @abstractmethod
    def parse(self) -> BoUniverse:
        """
        Parse the universe file and return the model.

        Returns:
            Parsed BoUniverse model

        Raises:
            ValueError: If parsing fails
        """
        pass

    def _load_file(self) -> bytes:
        """
        Load file content from path or stream.

        Returns:
            Raw file content as bytes
        """
        if isinstance(self.file_path, (str, Path)):
            path = Path(self.file_path)
            if not path.exists():
                raise FileNotFoundError(f"File not found: {self.file_path}")
            return path.read_bytes()
        elif hasattr(self.file_path, 'read'):
            # File-like object
            content = self.file_path.read()
            if isinstance(content, str):
                content = content.encode('utf-8')
            return content
        else:
            raise ValueError(f"Invalid file_path type: {type(self.file_path)}")

    def _detect_file_type(self, content: bytes) -> str:
        """
        Detect if content is UNX, UNV, or archive.

        Args:
            content: Raw file content

        Returns:
            File type: 'unx', 'unv', 'zip', or 'unknown'
        """
        # Check for ZIP archive (packaged universe)
        # Some UNV files have null-byte padding before the PK signature
        if content[:4] == b'PK\x03\x04' or b'PK\x03\x04' in content[:64]:
            return 'zip'

        # Check for XML header
        if content[:5] == b'<?xml' or content[:3] == b'\xef\xbb\xbf':
            # Try to detect based on content
            text = content[:2000].decode('utf-8', errors='ignore').lower()
            if 'informationdesign' in text or 'unx' in text:
                return 'unx'
            elif 'universedesign' in text or 'unv' in text:
                return 'unv'
            return 'xml'

        return 'unknown'

    def _extract_archive(self, content: bytes) -> bytes:
        """
        Extract XML content from packaged universe archive.

        Args:
            content: ZIP archive content

        Returns:
            Extracted XML content
        """
        log_info("Extracting packaged universe archive")
        # Strip any null-byte padding before the PK signature
        pk_offset = content.find(b'PK\x03\x04')
        if pk_offset > 0:
            log_info(f"Stripping {pk_offset} bytes of padding before ZIP signature")
            content = content[pk_offset:]
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            # Look for main universe XML file
            xml_files = [
                f for f in zf.namelist()
                if f.endswith('.xml') or f.endswith('.unx') or f.endswith('.unv')
            ]

            if not xml_files:
                raise ValueError("No XML files found in archive")

            # Prefer files with 'universe' in the name
            universe_files = [f for f in xml_files if 'universe' in f.lower()]
            target_file = universe_files[0] if universe_files else xml_files[0]

            log_info(f"Extracting: {target_file}")
            return zf.read(target_file)

    def _parse_xml(self) -> ET.Element:
        """
        Parse the loaded XML content.

        Returns:
            Root element of parsed XML
        """
        if self._raw_content is None:
            self._raw_content = self._load_file()

        content = self._raw_content
        file_type = self._detect_file_type(content)

        if file_type == 'zip':
            content = self._extract_archive(content)

        return parse_xml_string(content, remove_namespaces=True)

    def _sanitize_name(self, name: str, max_length: int = 128) -> str:
        """
        Sanitize a name for Power BI compatibility.

        Args:
            name: Original name
            max_length: Maximum allowed length

        Returns:
            Sanitized name
        """
        if not name:
            return "Unnamed"

        # Remove invalid characters
        sanitized = ''.join(c if c not in self.INVALID_CHARS else '_' for c in name)

        # Replace multiple underscores with single
        sanitized = re.sub(r'_+', '_', sanitized)

        # Strip leading/trailing underscores
        sanitized = sanitized.strip('_')

        # Handle reserved words
        if sanitized.lower() in self.RESERVED_WORDS:
            sanitized = f"{sanitized}_"

        # Truncate if needed
        if len(sanitized) > max_length:
            sanitized = sanitized[:max_length]

        return sanitized or "Unnamed"

    def _map_data_type(self, bo_type: str) -> str:
        """
        Map SAP BO data type to internal type string.

        Args:
            bo_type: SAP BO data type

        Returns:
            Mapped type string
        """
        type_lower = bo_type.lower() if bo_type else 'character'

        mapping = {
            'character': 'string',
            'char': 'string',
            'varchar': 'string',
            'nvarchar': 'string',
            'text': 'string',
            'long text': 'string',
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
            'tinyint': 'int64',
            'date': 'date',
            'datetime': 'datetime',
            'timestamp': 'datetime',
            'time': 'time',
            'boolean': 'boolean',
            'bool': 'boolean',
            'bit': 'boolean',
            'blob': 'binary',
            'binary': 'binary',
            'varbinary': 'binary',
            'image': 'binary',
        }

        return mapping.get(type_lower, 'string')

    def _map_cardinality(self, bo_cardinality: str) -> str:
        """
        Map SAP BO cardinality to standard format.

        Args:
            bo_cardinality: SAP BO cardinality string

        Returns:
            Standard cardinality string
        """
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

    def _add_error(self, message: str, source: Optional[str] = None) -> None:
        """Add an error message."""
        full_message = f"[{source}] {message}" if source else message
        self.errors.append(full_message)
        log_error(full_message)

    def get_warnings(self) -> list[str]:
        """Get all warnings generated during parsing."""
        return self.warnings.copy()

    def get_errors(self) -> list[str]:
        """Get all errors generated during parsing."""
        return self.errors.copy()
