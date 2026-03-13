"""
Binary UNV Parser for SAP BO Migrator.

Parses proprietary binary UNV files (SAP Universe Design Tool legacy format)
by extracting structured data from the binary content and converting to
the same BoUniverse model that the XML-based UnvParser produces.

This parser handles the binary/ZIP-packaged UNV format that cannot be
parsed as XML. It uses regex-based string extraction to locate tables,
joins, objects, and connection metadata from the raw binary content.

Binary UNV files contain length-prefixed strings and well-known section
markers (e.g. 'Tables;', 'Objects;', 'Joins;') that this parser uses
to orient itself within the file.
"""

import io
import re
import struct
import zipfile
import zlib
from pathlib import Path
from typing import Optional, Union

from ..common.log_utils import log_info, log_warning, log_error, log_debug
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


class UnvBinaryParser(BaseUniverseParser):
    """
    Parser for binary UNV files (Universe Design Tool proprietary format).

    UNV binary files are ZIP-like archives or raw binary streams containing
    structured data with length-prefixed strings and content section markers.
    """

    # Content section markers in UNV binary files
    _SECTION_MARKERS = (
        b'Objects;', b'Tables;', b'Columns;', b'Contexts;',
        b'Virtual Tables;', b'Parameters;', b'Columns Id;',
        b'Joins;', b'Parameters_6_0;',
    )

    def __init__(
        self,
        file_path: Union[str, Path],
        config: Optional[dict] = None,
    ):
        super().__init__(file_path, config)
        self._content: Optional[bytes] = None
        self._search_content: Optional[bytes] = None
        self._section_offsets: dict[str, int] = {}
        self._zip_sections: dict[str, bytes] = {}

    def parse(self) -> BoUniverse:
        """Parse binary UNV file and return universe model."""
        log_info(f"Parsing binary UNV file: {self.file_path}")

        # Load raw content
        self._content = self._load_file()
        self._search_content = self._get_search_content(self._content)
        log_info(f"Loaded {len(self._content)} bytes")

        # Extract ZIP section data
        self._extract_zip_sections()

        # Find section offsets
        self._find_section_offsets()

        # Extract universe metadata
        universe_name = self._extract_universe_name_binary()
        dbms_engine = self._extract_dbms_engine()

        log_info(f"Universe name: {universe_name}")
        log_info(f"DBMS engine: {dbms_engine}")

        # Extract tables with columns
        tables = self._extract_tables_regex()
        self._populate_table_columns(tables)
        total_cols = sum(len(t.columns) for t in tables)
        log_info(f"Extracted {len(tables)} tables with {total_cols} columns")

        # Extract joins
        joins = self._extract_joins_regex()
        log_info(f"Extracted {len(joins)} joins")

        # Extract objects (business layer)
        objects = self._extract_objects_regex()
        log_info(f"Extracted {len(objects)} objects")

        # Build connection
        schema = self._extract_schema()
        connection = BoConnection(
            name="DefaultConnection",
            database_type=self._normalize_dbms(dbms_engine),
            server="",
            database="",
            schema=schema,
        )

        universe = BoUniverse(
            name=self._sanitize_name(universe_name),
            description=None,
            connection=connection,
            tables=tables,
            joins=joins,
            objects=objects,
            hierarchies=[],
            filters=[],
            file_type='unv',
            version='binary_regex',
        )

        self.universe = universe
        return universe

    # ======================================================================
    # Section offset discovery
    # ======================================================================

    def _get_search_content(self, content: bytes) -> bytes:
        """Trim archive directory metadata from the search window."""
        central_dir = content.find(b'PK\x01\x02')
        if central_dir != -1:
            return content[:central_dir]
        return content

    def _extract_zip_sections(self) -> None:
        """Extract named data sections from the ZIP-packaged UNV file."""
        try:
            content = self._search_content or self._content
            pos = 0

            while True:
                pos = content.find(b'PK\x03\x04', pos)
                if pos == -1:
                    break
                if pos + 30 > len(content):
                    break

                method = struct.unpack('<H', content[pos + 8:pos + 10])[0]
                comp_size = struct.unpack('<I', content[pos + 18:pos + 22])[0]
                fname_len = struct.unpack('<H', content[pos + 26:pos + 28])[0]
                extra_len = struct.unpack('<H', content[pos + 28:pos + 30])[0]

                if fname_len == 0:
                    pos += 4
                    continue

                fname = content[pos + 30:pos + 30 + fname_len].decode(
                    'ascii', errors='ignore'
                )
                data_start = pos + 30 + fname_len + extra_len
                data_end = data_start + comp_size

                if data_end > len(content):
                    pos += 4
                    continue

                raw_payload = content[data_start:data_end]
                payload = self._decode_zip_payload(raw_payload, method)
                if payload is not None and fname and not fname.endswith('/'):
                    self._zip_sections[fname] = payload

                pos = max(data_end, pos + 4)

            log_info(f"Extracted {len(self._zip_sections)} ZIP sections")
        except Exception as e:
            log_warning(f"Error extracting ZIP sections: {e}")

    def _find_section_offsets(self) -> None:
        """Find content section offsets in binary."""
        content = self._search_content or self._content
        for marker in self._SECTION_MARKERS:
            search = b'\x00' + marker
            idx = content.find(search)
            if idx != -1:
                key = marker.decode('ascii')
                self._section_offsets[key] = idx + len(search)

    def _decode_zip_payload(self, raw_payload: bytes, method: int) -> Optional[bytes]:
        """Decode a ZIP local-file payload."""
        if method == 0:
            return raw_payload
        if method == 8:
            try:
                return zlib.decompress(raw_payload, -15)
            except Exception as e:
                log_warning(f"Failed to inflate ZIP section: {e}")
                return None

        log_warning(f"Unsupported ZIP compression method in UNV: {method}")
        return None

    # ======================================================================
    # Metadata extraction
    # ======================================================================

    def _extract_universe_name_binary(self) -> str:
        """Extract universe name from Parameters section."""
        if 'Parameters;' in self._section_offsets:
            try:
                offset = self._section_offsets['Parameters;']
                f = io.BytesIO(self._content)
                f.seek(offset)
                f.read(8)  # skip 2 ints
                _filename = self._read_string(f)
                name = self._read_string(f)
                if name:
                    return name
            except Exception:
                pass
        return self._get_filename_stem()

    def _extract_dbms_engine(self) -> str:
        """Extract DBMS engine from Parameters or raw content."""
        content = self._search_content or self._content
        for engine in [b'Teradata', b'Oracle', b'SQL Server', b'PostgreSQL',
                       b'MySQL', b'Netezza', b'DB2', b'Sybase', b'HANA']:
            if engine in content[:20000]:
                return engine.decode('ascii')
        return 'unknown'

    def _extract_schema(self) -> Optional[str]:
        """Extract schema name from Tables section."""
        if 'Tables;' in self._section_offsets:
            try:
                offset = self._section_offsets['Tables;']
                f = io.BytesIO(self._content)
                f.seek(offset)
                f.read(2)  # skip 2 bytes
                _user = self._read_string(f)
                schema = self._read_string(f)
                return schema
            except Exception:
                pass
        return None

    # ======================================================================
    # Table extraction
    # ======================================================================

    def _extract_tables_regex(self) -> list[BoTable]:
        """Extract table names from binary using regex patterns."""
        tables = []
        seen = set()
        content = self._search_content or self._content

        # Pattern: schema.table references (null-terminated) in content
        for m in re.finditer(rb'\x00([\w]+\.[\w]+)\x00', content):
            ref = m.group(1).decode('ascii', errors='ignore')
            if '.' in ref and ref not in seen:
                parts = ref.split('.', 1)
                schema_name = parts[0]
                table_name = parts[1]
                # Filter out non-table patterns
                looks_like_table = (
                    len(table_name) > 2 and
                    not table_name.startswith('0') and
                    (
                        (schema_name.replace('_', '').isalnum() and '_' in schema_name.upper()) or
                        schema_name.upper().endswith('BASEVIEW') or
                        schema_name.upper().endswith('DATA') or
                        schema_name.upper().endswith('WORK')
                    )
                )
                if looks_like_table:
                    seen.add(ref)
                    tables.append(BoTable(
                        name=self._sanitize_name(table_name),
                        physical_name=table_name,
                        schema=schema_name,
                        columns=[],
                    ))

        # Fallback: read from Tables; section if regex found nothing
        if 'Tables;' in self._section_offsets and not tables:
            tables = self._read_tables_from_section()

        return tables

    def _read_tables_from_section(self) -> list[BoTable]:
        """Read tables from the Tables; binary section."""
        tables = []
        try:
            offset = self._section_offsets['Tables;']
            f = io.BytesIO(self._content)
            f.seek(offset)
            f.read(2)
            _user = self._read_string(f)
            schema = self._read_string(f)
            max_id = struct.unpack('<I', f.read(4))[0]
            count = struct.unpack('<I', f.read(4))[0]

            if count > 5000:
                return tables

            for i in range(count):
                try:
                    table = self._read_single_table(f, schema)
                    if table:
                        tables.append(table)
                except Exception:
                    break

        except Exception as e:
            log_warning(f"Error reading tables section: {e}")

        return tables

    def _read_single_table(self, f: io.BytesIO, schema: str) -> Optional[BoTable]:
        """Read a single table record from binary stream."""
        try:
            id_ = struct.unpack('<I', f.read(4))[0]
            f.read(19)  # skip
            name = self._read_string(f)
            if not name or len(name) > 200:
                return None
            parent_id = struct.unpack('<I', f.read(4))[0]
            f.read(9)
            flag = struct.unpack('<?', f.read(1))[0]
            if flag:
                count = struct.unpack('<H', f.read(2))[0]
                if count > 10000:
                    return None
                f.read(4 * count + 3)
            else:
                f.read(1)

            return BoTable(
                name=self._sanitize_name(name),
                physical_name=name,
                schema=schema,
                columns=[],
                alias=name if parent_id != 0 else None,
            )
        except Exception:
            return None

    # ======================================================================
    # Column extraction from UNW_Storage/Tables/Tables
    # ======================================================================

    def _populate_table_columns(self, tables: list[BoTable]) -> None:
        """Populate columns for each table from UNW_Storage/Tables/Tables.

        The UNW_Storage section contains table records with inline column
        definitions. Each table entry is: schema.table_name (null-terminated),
        followed by 3 null padding bytes, a LE32 column count, then column
        records. Each column record is:
          LE32(col_id) + LE32(0) + LE32(name_len) + name + 12 trailing bytes
        """
        data = self._zip_sections.get('UNW_Storage/Tables/Tables')
        if not data:
            log_warning("UNW_Storage/Tables/Tables not found in ZIP")
            return

        # Parse columns for all schema.table entries in UNW_Storage
        table_columns = self._parse_unw_table_columns(data)
        if not table_columns:
            return

        # Match extracted columns to our table list by physical name
        matched = 0
        for table in tables:
            # Try schema.physical_name first
            full_key = f"{table.schema}.{table.physical_name}" if table.schema else None
            cols = table_columns.get(full_key) if full_key else None

            # Try just physical_name across all schemas
            if cols is None:
                for key, val in table_columns.items():
                    if '.' in key and key.split('.', 1)[1] == table.physical_name:
                        cols = val
                        break

            if cols:
                table.columns = cols
                matched += 1

        log_info(f"Matched columns for {matched}/{len(tables)} tables")

    def _parse_unw_table_columns(self, data: bytes) -> dict[str, list[BoColumn]]:
        """Parse table columns from UNW_Storage/Tables/Tables binary data."""
        result = {}
        type_map = {
            1: 'int64',
            2: 'string',
            3: 'datetime',
            4: 'double',
        }

        for m in re.finditer(rb'(\w{3,30}\.\w{3,60})\x00', data):
            full_name = m.group(1).decode('ascii', errors='ignore')
            name_end = m.end()

            # After table name: 3 null bytes + LE32(col_count)
            count_pos = name_end + 3
            if count_pos + 4 > len(data):
                continue
            col_count = struct.unpack('<I', data[count_pos:count_pos + 4])[0]
            if col_count == 0 or col_count > 500:
                continue

            # Parse column records
            cols = []
            cp = count_pos + 4
            ok = True
            table_name = full_name.split('.', 1)[1] if '.' in full_name else full_name

            for _ in range(col_count):
                if cp + 12 > len(data):
                    ok = False
                    break
                col_name_len = struct.unpack('<I', data[cp + 8:cp + 12])[0]
                if col_name_len == 0 or col_name_len > 200:
                    ok = False
                    break
                if cp + 12 + col_name_len + 12 > len(data):
                    ok = False
                    break

                col_name = data[cp + 12:cp + 12 + col_name_len].decode(
                    'ascii', errors='ignore'
                )
                type_byte = data[cp + 12 + col_name_len]
                cp = cp + 12 + col_name_len + 12

                cols.append(BoColumn(
                    name=self._sanitize_name(col_name),
                    physical_name=col_name,
                    data_type=type_map.get(type_byte, 'string'),
                    source_table=table_name,
                ))

            if ok and len(cols) == col_count:
                result[full_name] = cols

        log_info(f"Parsed columns for {len(result)} tables from UNW_Storage")
        return result

    # ======================================================================
    # Join extraction
    # ======================================================================

    def _extract_joins_regex(self) -> list[BoJoin]:
        """Extract join expressions from binary content."""
        joins = []
        seen = set()
        content = (self._search_content or self._content).decode('latin1', errors='ignore')
        ident = r'"[^"\r\n]+"|[A-Za-z_][\w$]*'
        join_pattern = re.compile(
            rf'(({ident})(?:\.({ident})){{1,3}})\s*=\s*(({ident})(?:\.({ident})){{1,3}})'
        )

        for m in join_pattern.finditer(content):
            full = m.group(0)
            full_upper = full.upper()
            if any(token in full_upper for token in ('LEGACY_PLATFORM', 'COALESCE(', 'CASE ', ' WHEN ', ' THEN ')):
                continue

            left_parts = self._split_identifier(m.group(1))
            right_parts = self._split_identifier(m.group(4))
            if len(left_parts) < 2 or len(right_parts) < 2:
                continue

            left_table, left_col = left_parts[-2], left_parts[-1]
            right_table, right_col = right_parts[-2], right_parts[-1]
            if len(left_table) <= 1 or len(right_table) <= 1:
                continue

            key = (
                tuple(left_parts),
                tuple(right_parts),
            )
            if key in seen:
                continue

            seen.add(key)
            joins.append(BoJoin(
                name=f"Join_{len(joins)}",
                left_table=self._sanitize_name(left_table),
                left_column=self._sanitize_name(left_col),
                right_table=self._sanitize_name(right_table),
                right_column=self._sanitize_name(right_col),
                cardinality='N:1',
            ))

        return joins

    # ======================================================================
    # Object extraction
    # ======================================================================

    def _extract_objects_regex(self) -> list[BoObject]:
        """Extract business objects from binary content."""
        section_content = self._zip_sections.get('Objects;')
        if section_content:
            objects = self._extract_objects_from_section(section_content)
            if objects:
                return objects

        return self._extract_objects_fallback()

    def _extract_objects_from_section(self, data: bytes) -> list[BoObject]:
        """Parse objects from the packed Objects; section."""
        objects = []
        seen = set()
        candidates = self._extract_length_prefixed_strings(data)

        for candidate in candidates:
            expr = candidate['text']
            if not self._looks_like_object_expression(expr):
                continue

            context = [
                item for item in candidates
                if item['end'] <= candidate['start'] and candidate['start'] - item['end'] <= 260
            ]
            name_candidate = self._select_object_name_candidate(context)
            if name_candidate is None:
                name = self._derive_object_name(expr)
            else:
                name = name_candidate['text']

            if not name:
                continue

            description_candidate = self._select_object_description_candidate(
                context,
                name_candidate['end'] if name_candidate else None,
            )
            key = (name, expr)
            if key in seen:
                continue

            seen.add(key)
            objects.append(BoObject(
                name=self._sanitize_name(name),
                expression=expr,
                data_type=self._infer_data_type(expr),
                object_type=self._infer_object_type(expr, name),
                description=description_candidate['text'] if description_candidate else None,
            ))

        return objects

    def _extract_objects_fallback(self) -> list[BoObject]:
        """Fallback object parsing from the raw binary body."""
        objects = []
        seen = set()
        content = self._search_content or self._content

        for m in re.finditer(
            rb'@aggregate_aware\(([^)]{5,2000})\)',
            content,
        ):
            expr = m.group(0).decode('ascii', errors='ignore')
            name = self._derive_object_name(expr)
            if not name:
                continue

            key = (name, expr)
            if key in seen:
                continue

            seen.add(key)
            objects.append(BoObject(
                name=self._sanitize_name(name),
                expression=expr,
                data_type=self._infer_data_type(expr),
                object_type=self._infer_object_type(expr, name),
            ))

        for m in re.finditer(
            rb'(?<![\w])((?:sum|count|avg|min|max)\s*\([^)]{5,500}\))',
            content,
            re.IGNORECASE,
        ):
            expr = m.group(1).decode('ascii', errors='ignore')
            name = self._derive_object_name(expr)
            if not name:
                continue

            key = (name, expr)
            if key in seen:
                continue

            seen.add(key)
            objects.append(BoObject(
                name=self._sanitize_name(name),
                expression=expr,
                data_type='double',
                object_type='measure',
            ))

        return objects

    # ======================================================================
    # Utility methods
    # ======================================================================

    def _read_string(self, f: io.BytesIO) -> Optional[str]:
        """Read a length-prefixed string from binary stream."""
        raw = f.read(2)
        if len(raw) < 2:
            return None
        length = struct.unpack('<H', raw)[0]
        if length and length < 50000:
            s = f.read(length)
            s = s.replace(b'\r', b'').replace(b'\n', b'')
            return s.decode('utf-8', errors='replace')
        return None

    def _get_filename_stem(self) -> str:
        """Get filename without extension."""
        if isinstance(self.file_path, str):
            return Path(self.file_path).stem
        return "Universe"

    def _normalize_dbms(self, engine: str) -> str:
        """Normalize DBMS engine name."""
        engine_lower = engine.lower() if engine else ''
        if 'teradata' in engine_lower:
            return 'teradata'
        elif 'oracle' in engine_lower:
            return 'oracle'
        elif 'sql server' in engine_lower or 'sqlserver' in engine_lower:
            return 'sqlserver'
        elif 'postgres' in engine_lower:
            return 'postgresql'
        elif 'hana' in engine_lower:
            return 'hana'
        elif 'mysql' in engine_lower:
            return 'mysql'
        return 'sqlserver'

    def _infer_object_type(self, expression: str, name: str) -> str:
        """Infer if an object is a dimension or measure."""
        expr_upper = expression.upper() if expression else ''
        name_upper = name.upper() if name else ''

        if any(agg in expr_upper for agg in ['SUM(', 'COUNT(', 'AVG(', 'MIN(', 'MAX(']):
            return 'measure'
        if any(kw in name_upper for kw in ['AMOUNT', 'TOTAL', 'COUNT', 'SUM', 'AVG', 'REVENUE', 'COST', 'RATE', 'PCT']):
            return 'measure'
        return 'dimension'

    def _infer_data_type(self, expression: str) -> str:
        """Infer data type from expression."""
        expr_upper = expression.upper() if expression else ''
        if any(agg in expr_upper for agg in ['SUM(', 'AVG(', 'AMT_', 'RATE', 'PCT']):
            return 'double'
        if 'COUNT(' in expr_upper:
            return 'int64'
        if any(dt in expr_upper for dt in ['DATE', 'DT2_', 'DTE_']):
            return 'datetime'
        return 'string'

    def _split_identifier(self, identifier: str) -> list[str]:
        """Split a dotted identifier into clean path parts."""
        parts = re.findall(r'"([^"]+)"|([A-Za-z_][\w$]*)', identifier)
        cleaned = [(quoted or bare).strip() for quoted, bare in parts]
        return [part for part in cleaned if part]

    def _extract_length_prefixed_strings(
        self,
        data: bytes,
        min_len: int = 3,
        max_len: int = 4096,
    ) -> list[dict[str, Union[int, str]]]:
        """Extract printable strings referenced by 2-byte or 4-byte length prefixes."""
        candidates: dict[tuple[int, int], dict[str, Union[int, str]]] = {}

        for offset in range(max(0, len(data) - 4)):
            for fmt, width in (('<H', 2), ('<I', 4)):
                if offset + width > len(data):
                    continue
                length = struct.unpack_from(fmt, data, offset)[0]
                end = offset + width + length
                if length < min_len or length > max_len or end > len(data):
                    continue

                raw = data[offset + width:end]
                if not raw or not all(32 <= byte < 127 for byte in raw):
                    continue

                text = raw.decode('latin1', errors='ignore').strip()
                if not text:
                    continue

                candidates[(offset, end)] = {
                    'start': offset,
                    'end': end,
                    'text': text,
                }

        return [candidates[key] for key in sorted(candidates)]

    def _looks_like_object_expression(self, text: str) -> bool:
        """Identify likely object formulas inside the Objects; section."""
        upper = text.upper()
        ident = r'"[^"\r\n]+"|[A-Za-z_][\w$]*'

        if '@AGGREGATE_AWARE(' in upper:
            return True
        if re.search(r'[A-Za-z_][\w$]*\s*\(', text):
            return True
        if re.search(rf'(?:{ident})(?:\.(?:{ident})){1,3}', text):
            return True
        return False

    def _looks_like_object_description(self, text: str) -> bool:
        """Heuristic check for description strings near object formulas."""
        lower = text.lower()
        description_markers = (
            'assigned ',
            'associated ',
            'description of ',
            'as defined by ',
            'as per ',
            'should only ',
            'should be used ',
            'unique ',
            'indicator ',
            'this attribute ',
            'shows if ',
            'possible values ',
        )
        return (
            text.endswith('.') or
            lower.startswith(description_markers) or
            any(marker in lower for marker in description_markers)
        )

    def _looks_like_noise_text(self, text: str) -> bool:
        """Filter out binary noise that decodes to short tokens."""
        stripped = text.strip()
        if len(stripped) < 3:
            return True
        if re.fullmatch(r'[0-9A-Za-z]{3,4}', stripped) and any(ch.isdigit() for ch in stripped):
            return True
        return False

    def _select_object_name_candidate(
        self,
        candidates: list[dict[str, Union[int, str]]],
    ) -> Optional[dict[str, Union[int, str]]]:
        """Select the best display-name candidate preceding an expression."""
        reserved = {'Dimension', 'Measure', 'Detail', 'Condition', 'Filter'}

        for candidate in reversed(candidates):
            text = str(candidate['text']).strip()
            if text in reserved:
                continue
            if self._looks_like_noise_text(text):
                continue
            if self._looks_like_object_description(text):
                continue
            if self._looks_like_object_expression(text):
                continue
            return candidate

        return None

    def _select_object_description_candidate(
        self,
        candidates: list[dict[str, Union[int, str]]],
        after_offset: Optional[int],
    ) -> Optional[dict[str, Union[int, str]]]:
        """Select the nearest description candidate between the name and formula."""
        for candidate in reversed(candidates):
            if after_offset is not None and int(candidate['start']) < after_offset:
                continue
            text = str(candidate['text']).strip()
            if self._looks_like_object_description(text):
                return candidate

        return None

    def _derive_object_name(self, expression: str) -> Optional[str]:
        """Infer a fallback object name from the expression payload."""
        quoted_refs = re.findall(r'"([^"]+)"', expression)
        if quoted_refs:
            return quoted_refs[0]

        refs = re.findall(
            r'([A-Za-z_][\w$]*(?:\.[A-Za-z_][\w$]*){1,3})',
            expression,
        )
        for ref in refs:
            parts = self._split_identifier(ref)
            if len(parts) >= 2:
                return parts[-1]
        return None

    @staticmethod
    def is_binary_unv(file_path: Union[str, Path]) -> bool:
        """Check if a UNV file is in binary format (not XML)."""
        try:
            with open(file_path, 'rb') as f:
                header = f.read(64)

            # Check for null-padded ZIP (binary UNV)
            if b'PK\x03\x04' in header:
                return True

            # Check for XML header (not binary)
            if header.lstrip(b'\x00\xef\xbb\xbf')[:5] == b'<?xml':
                return False

            # Check for UNV binary markers in first few KB
            with open(file_path, 'rb') as f:
                content = f.read(8192)
            if b'Parameters;' in content or b'Tables;' in content:
                return True

            # If it's not XML and not empty, assume binary
            return len(header) > 0 and header[:5] != b'<?xml'

        except Exception:
            return False
