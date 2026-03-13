"""
Crystal Reports parser for SAP BO Migrator.

Crystal migration requires both:
- `.rpt`: source Crystal report document (OLE compound document)
- `.rdl`: paginated report definition exported for Power BI / SSRS

The parser combines Crystal report metadata from the `.rpt` with the dataset,
connection, and parameter definitions from the `.rdl`.
"""

from __future__ import annotations

import io
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from xml.etree import ElementTree as ET

from ..common.log_utils import log_info, log_warning
from ..models import (
    BoColumn,
    BoConnection,
    BoFilter,
    BoObject,
    BoQueryParameter,
    BoTable,
    BoUniverse,
)
from .base_parser import BaseUniverseParser

try:
    import olefile  # type: ignore
except ImportError:  # pragma: no cover - exercised via runtime fallback
    olefile = None


class CrystalReportParser(BaseUniverseParser):
    """Parser for Crystal Reports migrations that require both `.rpt` and `.rdl`."""

    CFB_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    FIELD_REFERENCE_PATTERN = re.compile(r"Fields!(?P<name>[^!.]+)\.Value", re.IGNORECASE)
    PARAMETER_REFERENCE_PATTERN = re.compile(r"Parameters!(?P<name>[^!.]+)\.Value", re.IGNORECASE)
    UNSUPPORTED_EXPRESSION_PATTERN = re.compile(
        r"\b("
        r"Globals|ReportItems|Lookup|LookupSet|MultiLookup|Previous|RunningValue|RowNumber|"
        r"Aggregate|Code|Variables"
        r")!",
        re.IGNORECASE,
    )

    def __init__(
        self,
        rpt_path: str | Path,
        rdl_path: str | Path,
        config: Optional[dict] = None,
    ):
        super().__init__(file_path=rpt_path, config=config)
        self.rpt_path = str(rpt_path)
        self.rdl_path = str(rdl_path)
        self.rdl_root: Optional[ET.Element] = None
        self._rdl_ns: dict[str, str] = {}

    def parse(self) -> BoUniverse:
        """Parse the Crystal `.rpt` and `.rdl` pair into a `BoUniverse`."""
        log_info(
            f"Parsing Crystal report pair: RPT={self.rpt_path}, RDL={self.rdl_path}"
        )

        self._validate_input_files()

        self._raw_content = Path(self.rpt_path).read_bytes()
        if not self._is_compound_document(self._raw_content):
            raise ValueError(f"Invalid Crystal Reports file format: {self.rpt_path}")

        self.rdl_root = ET.parse(self.rdl_path).getroot()
        self._rdl_ns = {"rdl": self._extract_namespace(self.rdl_root)}

        rpt_metadata = self._extract_report_metadata()
        connection = self._parse_connection()
        tables, objects = self._parse_datasets()
        filters = self._parse_report_parameters()

        if not tables:
            self._add_warning(
                "No datasets were found in the Crystal paginated report (.rdl).",
                source="crystal_report",
            )

        self.universe = BoUniverse(
            name=self._extract_report_name(rpt_metadata),
            description=self._extract_report_description(rpt_metadata),
            connection=connection,
            tables=tables,
            joins=[],
            objects=objects,
            hierarchies=[],
            filters=filters,
            file_type="crystal_reports",
            version=rpt_metadata.get("application_name") or self._extract_rdl_version(),
            created_by=rpt_metadata.get("last_saved_by") or rpt_metadata.get("author"),
            modified_date=rpt_metadata.get("last_saved_time")
            or rpt_metadata.get("filesystem_modified"),
        )

        skipped_fields = self._count_skipped_calculated_fields()
        if skipped_fields:
            self._add_warning(
                f"Skipped {skipped_fields} RDL calculated field(s); Crystal formula-to-DAX "
                "conversion is not implemented yet.",
                source="crystal_report",
            )

        log_info(
            f"Crystal report parsed: {self.universe.name} "
            f"({len(tables)} datasets, {len(objects)} objects, {len(filters)} parameters)"
        )
        return self.universe

    @classmethod
    def is_crystal_report(cls, file_path: str | Path) -> bool:
        """Check whether a file is a Crystal `.rpt` document."""
        path = Path(file_path)
        if path.suffix.lower() != ".rpt":
            return False
        try:
            return cls._is_compound_document(path.read_bytes()[: len(cls.CFB_MAGIC)])
        except OSError:
            return False

    @staticmethod
    def is_paginated_report(file_path: str | Path) -> bool:
        """Check whether a file is a paginated report definition (`.rdl`)."""
        path = Path(file_path)
        if path.suffix.lower() != ".rdl":
            return False
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError:
            return False
        return root.tag.endswith("Report")

    @classmethod
    def _is_compound_document(cls, content: bytes) -> bool:
        """Check OLE compound-document signature."""
        return content.startswith(cls.CFB_MAGIC)

    def _validate_input_files(self) -> None:
        """Validate that both required Crystal input files exist and are typed correctly."""
        rpt = Path(self.rpt_path)
        rdl = Path(self.rdl_path)

        if not rpt.exists():
            raise FileNotFoundError(f"Crystal report file not found: {self.rpt_path}")
        if not rdl.exists():
            raise FileNotFoundError(f"Crystal paginated report not found: {self.rdl_path}")
        if rpt.suffix.lower() != ".rpt":
            raise ValueError(f"Crystal source file must be a .rpt: {self.rpt_path}")
        if rdl.suffix.lower() != ".rdl":
            raise ValueError(f"Crystal paginated file must be a .rdl: {self.rdl_path}")

    def _parse_connection(self) -> Optional[BoConnection]:
        """Extract the primary data source from the RDL file."""
        data_sources = self._findall("./rdl:DataSources/rdl:DataSource")
        if not data_sources:
            return None

        if len(data_sources) > 1:
            self._add_warning(
                f"Multiple RDL data sources found ({len(data_sources)}). Using the first one.",
                source="crystal_report",
            )

        data_source = data_sources[0]
        connection_props = self._find(data_source, "rdl:ConnectionProperties")
        provider = self._text(connection_props, "rdl:DataProvider") or "SQL"
        connect_string = self._text(connection_props, "rdl:ConnectString") or ""
        connect_info = self._parse_connect_string(connect_string)

        return BoConnection(
            name=data_source.attrib.get("Name", "CrystalDataSource"),
            database_type=self._map_provider(provider),
            server=connect_info.get("server", ""),
            database=connect_info.get("database", ""),
            schema=connect_info.get("schema"),
            connection_string=connect_string or None,
        )

    def _parse_datasets(self) -> tuple[list[BoTable], list[BoObject]]:
        """Parse RDL datasets into physical tables and semantic field objects."""
        tables: list[BoTable] = []
        objects: list[BoObject] = []

        for dataset_elem in self._findall("./rdl:DataSets/rdl:DataSet"):
            dataset_name = self._sanitize_name(
                dataset_elem.attrib.get("Name") or "CrystalDataSet"
            )
            query_elem = self._find(dataset_elem, "rdl:Query")
            data_source_name = self._text(query_elem, "rdl:DataSourceName")
            command_text = self._text(query_elem, "rdl:CommandText")
            query_parameters = self._parse_query_parameters(query_elem)

            columns: list[BoColumn] = []
            for field_elem in self._findall("rdl:Fields/rdl:Field", dataset_elem):
                field_name = self._sanitize_name(
                    field_elem.attrib.get("Name") or "Field"
                )
                type_name = self._text(field_elem, "rdl:TypeName") or "System.String"
                data_field = self._text(field_elem, "rdl:DataField")
                value_expr = self._text(field_elem, "rdl:Value")

                if data_field:
                    columns.append(
                        BoColumn(
                            name=field_name,
                            physical_name=data_field,
                            data_type=self._map_dotnet_type(type_name),
                            source_table=dataset_name,
                        )
                    )
                    objects.append(
                        BoObject(
                            name=field_name,
                            expression=f"{dataset_name}.{field_name}",
                            data_type=self._map_dotnet_type(type_name),
                            object_type="dimension",
                            description=f"RDL dataset field from {dataset_name}",
                            folder_path=dataset_name,
                            qualification="dimension",
                        )
                    )
                elif value_expr:
                    converted_expression = self._normalize_rdl_calculated_expression(
                        value_expr,
                        dataset_name=dataset_name,
                    )
                    if not converted_expression:
                        log_warning(
                            f"Skipping RDL calculated field '{field_name}' in dataset "
                            f"'{dataset_name}': expression is not supported yet"
                        )
                        continue

                    objects.append(
                        BoObject(
                            name=field_name,
                            expression=converted_expression,
                            data_type=self._infer_expression_type(value_expr),
                            object_type="dimension",
                            description=f"Calculated RDL dataset field from {dataset_name}",
                            folder_path=dataset_name,
                            qualification="dimension",
                        )
                    )

            description_parts = []
            if data_source_name:
                description_parts.append(f"Data source: {data_source_name}")
            if command_text:
                description_parts.append(f"Query: {command_text}")

            tables.append(
                BoTable(
                    name=dataset_name,
                    physical_name=dataset_name,
                    columns=columns,
                    is_derived=bool(command_text),
                    sql_expression=command_text,
                    description=" | ".join(description_parts) or None,
                    query_parameters=query_parameters,
                )
            )

        return tables, objects

    def _parse_report_parameters(self) -> list[BoFilter]:
        """Parse report parameters into BO-style filters."""
        filters: list[BoFilter] = []

        for param_elem in self._findall("./rdl:ReportParameters/rdl:ReportParameter"):
            name = self._sanitize_name(param_elem.attrib.get("Name") or "Parameter")
            prompt = self._text(param_elem, "rdl:Prompt")
            default_value = self._text(
                param_elem, "rdl:DefaultValue/rdl:Values/rdl:Value"
            )
            data_type = self._text(param_elem, "rdl:DataType")
            valid_values = [
                (value.text or "").strip()
                for value in self._findall(
                    "rdl:ValidValues/rdl:ParameterValues/rdl:ParameterValue/rdl:Value",
                    param_elem,
                )
                if (value.text or "").strip()
            ]
            filters.append(
                BoFilter(
                    name=name,
                    expression=default_value or f"=Parameters!{name}.Value",
                    description=prompt,
                    is_mandatory=not self._is_true(self._text(param_elem, "rdl:Nullable")),
                    data_type=data_type,
                    default_value=default_value,
                    valid_values=valid_values,
                    allow_multiple=self._is_true(self._text(param_elem, "rdl:MultiValue")),
                )
            )

        return filters

    def _parse_query_parameters(self, query_elem: Optional[ET.Element]) -> list[BoQueryParameter]:
        """Parse dataset SQL parameter bindings from the RDL query block."""
        if query_elem is None:
            return []

        parameters: list[BoQueryParameter] = []
        for query_param_elem in self._findall("rdl:QueryParameters/rdl:QueryParameter", query_elem):
            name = (query_param_elem.attrib.get("Name") or "").strip()
            expression = self._text(query_param_elem, "rdl:Value")
            prompt_name = None

            if expression:
                match = self.PARAMETER_REFERENCE_PATTERN.search(expression)
                if match:
                    prompt_name = self._sanitize_name(match.group("name").strip())

            if not name:
                continue

            parameters.append(
                BoQueryParameter(
                    name=name,
                    prompt_name=prompt_name,
                    expression=expression,
                )
            )

        return parameters

    def _extract_report_metadata(self) -> dict[str, Any]:
        """Extract report metadata from the `.rpt` OLE summary properties."""
        metadata: dict[str, Any] = {
            "filesystem_modified": self._filesystem_modified_time(),
        }

        if olefile is None:
            log_warning("olefile is not installed; Crystal metadata extraction is limited")
            return metadata

        try:
            ole_target: Any = self.rpt_path
            if not isinstance(self.rpt_path, (str, Path)):
                ole_target = io.BytesIO(self._raw_content or b"")

            with olefile.OleFileIO(ole_target) as ole:  # type: ignore[arg-type]
                summary = ole.get_metadata()
                metadata.update(
                    {
                        "title": self._clean_text(getattr(summary, "title", None)),
                        "subject": self._clean_text(getattr(summary, "subject", None)),
                        "author": self._clean_text(getattr(summary, "author", None)),
                        "comments": self._clean_text(getattr(summary, "comments", None)),
                        "application_name": self._clean_text(
                            getattr(summary, "creating_application", None)
                        ),
                        "last_saved_by": self._clean_text(
                            getattr(summary, "last_saved_by", None)
                        ),
                        "create_time": self._format_datetime(
                            getattr(summary, "create_time", None)
                        ),
                        "last_saved_time": self._format_datetime(
                            getattr(summary, "last_saved_time", None)
                        ),
                        "revision_number": self._clean_text(
                            getattr(summary, "revision_number", None)
                        ),
                    }
                )
        except Exception as exc:  # pragma: no cover - depends on local olefile/runtime
            self._add_warning(
                f"OLE metadata extraction failed: {exc}",
                source="crystal_report",
            )

        return metadata

    def _extract_report_name(self, metadata: dict[str, Any]) -> str:
        """Pick the best available report name."""
        title = metadata.get("title")
        if title:
            return self._sanitize_name(title)
        return self._sanitize_name(Path(self.rpt_path).stem)

    def _extract_report_description(self, metadata: dict[str, Any]) -> Optional[str]:
        """Build a concise description from Crystal and RDL metadata."""
        description_parts = [
            metadata.get("subject"),
            metadata.get("comments"),
            self._find_report_title(),
        ]
        description = " | ".join(part for part in description_parts if part)

        if description:
            return description

        app_name = metadata.get("application_name")
        if app_name:
            return f"Crystal Reports document created with {app_name}"

        return "Crystal Reports document"

    def _extract_rdl_version(self) -> Optional[str]:
        """Extract the RDL schema version from the root namespace."""
        if self.rdl_root is None:
            return None
        namespace = self._extract_namespace(self.rdl_root)
        if not namespace:
            return None
        return namespace.rsplit("/", 2)[-2] + "/" + namespace.rsplit("/", 1)[-1]

    def _find_report_title(self) -> Optional[str]:
        """Return the static report title when a dedicated ReportTitle textbox exists."""
        for textbox in self._findall(".//rdl:Textbox"):
            if textbox.attrib.get("Name") != "ReportTitle":
                continue
            for value_elem in self._findall(".//rdl:Value", textbox):
                value = (value_elem.text or "").strip()
                if value and not value.startswith("="):
                    return value
        return None

    def _count_skipped_calculated_fields(self) -> int:
        """Count RDL fields defined through expressions rather than raw data fields."""
        count = 0
        for field_elem in self._findall(".//rdl:DataSet/rdl:Fields/rdl:Field"):
            value_expr = self._text(field_elem, "rdl:Value")
            if (
                value_expr
                and not self._text(field_elem, "rdl:DataField")
                and not self._normalize_rdl_calculated_expression(
                    value_expr,
                    dataset_name="DataSet",
                )
            ):
                count += 1
        return count

    def _normalize_rdl_calculated_expression(
        self,
        expression: str,
        *,
        dataset_name: str,
    ) -> Optional[str]:
        """Normalize a dataset-level RDL expression into a BO-style formula."""
        if not expression:
            return None

        normalized = expression.strip()
        if normalized.startswith("="):
            normalized = normalized[1:].strip()

        if not normalized:
            return None

        if self.UNSUPPORTED_EXPRESSION_PATTERN.search(normalized):
            return None

        def replace_field_reference(match: re.Match) -> str:
            field_name = self._sanitize_name(match.group("name").strip())
            return f"{dataset_name}.{field_name}"

        def replace_parameter_reference(match: re.Match) -> str:
            param_name = self._sanitize_name(match.group("name").strip())
            return f"@Prompt('{param_name}')"

        normalized = self.FIELD_REFERENCE_PATTERN.sub(replace_field_reference, normalized)
        normalized = self.PARAMETER_REFERENCE_PATTERN.sub(
            replace_parameter_reference,
            normalized,
        )
        normalized = re.sub(r"\bNothing\b", "BLANK()", normalized, flags=re.IGNORECASE)
        normalized = re.sub(r"\bTrue\b", "TRUE()", normalized, flags=re.IGNORECASE)
        normalized = re.sub(r"\bFalse\b", "FALSE()", normalized, flags=re.IGNORECASE)
        normalized = re.sub(r"\bCStr\s*\(", "FORMAT(", normalized, flags=re.IGNORECASE)
        normalized = re.sub(r"\s+", " ", normalized).strip()

        return normalized or None

    @staticmethod
    def _infer_expression_type(expression: str) -> str:
        """Infer a BO-style datatype for an RDL calculated field."""
        expr_upper = (expression or "").strip().upper()

        if "FORMAT(" in expr_upper or "CSTR(" in expr_upper:
            return "String"

        if "TRUE" in expr_upper or "FALSE" in expr_upper:
            return "Boolean"

        if any(func in expr_upper for func in ("YEAR(", "MONTH(", "DAY(", "WEEK(")):
            return "Integer"

        if re.search(r'".+?"|\'.+?\'', expression or ""):
            return "String"

        if any(token in expr_upper for token in ("SUM(", "AVG(", "AVERAGE(", "COUNT(", "MIN(", "MAX(")):
            return "Decimal"

        if re.search(r"[-+*/]", expression or ""):
            return "Decimal"

        return "String"

    def _parse_connect_string(self, connect_string: str) -> dict[str, str]:
        """Parse common provider connect-string fragments."""
        parts = {}
        for item in connect_string.split(";"):
            if "=" not in item:
                continue
            key, value = item.split("=", 1)
            parts[key.strip().lower()] = value.strip()

        return {
            "server": parts.get("data source") or parts.get("server") or "",
            "database": parts.get("initial catalog") or parts.get("database") or "",
            "schema": parts.get("schema") or "",
        }

    def _map_provider(self, provider: str) -> str:
        """Map RDL data providers to BI Migrator connection types."""
        provider_upper = (provider or "").upper()
        if provider_upper == "SQL":
            return "sqlserver"
        if provider_upper in {"ORACLE", "OLEDB-ORACLE"}:
            return "oracle"
        if provider_upper in {"ODBC", "OLEDB"}:
            return "odbc"
        return provider.lower() or "sqlserver"

    def _map_dotnet_type(self, type_name: str) -> str:
        """Map .NET field types from RDL metadata to BO-style type names."""
        normalized = (type_name or "").strip().lower()
        mapping = {
            "system.string": "String",
            "system.int16": "Integer",
            "system.int32": "Integer",
            "system.int64": "BigInt",
            "system.byte": "Integer",
            "system.decimal": "Decimal",
            "system.double": "Double",
            "system.single": "Double",
            "system.boolean": "Boolean",
            "system.datetime": "DateTime",
            "system.date": "Date",
        }
        return mapping.get(normalized, "String")

    def _filesystem_modified_time(self) -> Optional[str]:
        """Fallback modified time from the `.rpt` file system metadata."""
        try:
            timestamp = Path(self.rpt_path).stat().st_mtime
        except OSError:
            return None

        return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()

    @staticmethod
    def _format_datetime(value: Any) -> Optional[str]:
        """Normalize OLE metadata timestamps."""
        if value is None:
            return None
        if isinstance(value, datetime):
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            return value.isoformat()
        return str(value)

    @staticmethod
    def _clean_text(value: Any) -> Optional[str]:
        """Normalize metadata text values."""
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @staticmethod
    def _extract_namespace(element: ET.Element) -> str:
        """Extract the XML namespace from a namespaced tag."""
        if element.tag.startswith("{"):
            return element.tag[1:].split("}", 1)[0]
        return ""

    @staticmethod
    def _is_true(value: Optional[str]) -> bool:
        """Return True for XML boolean-like strings."""
        return (value or "").strip().lower() in {"true", "1", "yes"}

    def _find(self, element: Optional[ET.Element], path: str) -> Optional[ET.Element]:
        """Namespace-aware element lookup."""
        if element is None:
            return None
        result = element.find(path, self._rdl_ns)
        if result is not None:
            return result
        return self._find_local_path(element, path)

    def _findall(self, path: str, element: Optional[ET.Element] = None) -> list[ET.Element]:
        """Namespace-aware element collection."""
        target = element if element is not None else self.rdl_root
        if target is None:
            return []
        return target.findall(path, self._rdl_ns)

    def _text(self, element: Optional[ET.Element], path: str) -> Optional[str]:
        """Read stripped child text from an XML element."""
        child = self._find(element, path)
        if child is None or child.text is None:
            return None
        value = child.text.strip()
        return value or None

    @staticmethod
    def _find_local_path(element: ET.Element, path: str) -> Optional[ET.Element]:
        """Find an XML child path by local tag names, ignoring namespaces."""
        current = element
        for segment in path.split("/"):
            local_name = segment.split(":")[-1]
            next_element = None
            for child in list(current):
                if child.tag.split("}")[-1] == local_name:
                    next_element = child
                    break
            if next_element is None:
                return None
            current = next_element
        return current
