"""
Metadata Extractor for SAP BO Migration.

Extracts and saves intermediate metadata during migration for debugging
and traceability. Follows the same pattern as Tableau migrator.

IMPORTANT: The output JSON format is aligned with Tableau migrator for consistency.
"""

import json
import shutil
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Optional, Any, List, Dict

from ..models import (
    BoUniverse,
    BoTable,
    BoColumn,
    BoObject,
    BoJoin,
    BoConnection,
    BoFilter,
    PbiModel,
    PbiTable,
    PbiRelationship,
)
from ..common.calculation_utils import is_actual_calculation
from ..common.log_utils import log_info, log_debug, log_warning


class ProjectStructureGenerator:
    """Generates the output directory structure for migration."""

    def __init__(self, output_dir: str):
        """
        Initialize the project structure generator.

        Args:
            output_dir: Base output directory for the migration
        """
        self.output_dir = Path(output_dir)
        self.base_dir = self.output_dir / "pbit"  # TMDL files go in pbit subdirectory
        self.extracted_dir = self.output_dir / "extracted"  # Parser output goes here

    def create_directory_structure(self) -> set[Path]:
        """
        Create the directory structure for migration output.

        Returns:
            Set of created directory paths
        """
        directories = [
            self.output_dir,
            self.extracted_dir,
            self.base_dir,
            self.base_dir / "Model",
            self.base_dir / "Model" / "tables",
            self.base_dir / "Model" / "cultures",
            self.base_dir / "Report",
            self.base_dir / "Report" / "sections",
        ]

        created_dirs = set()
        for dir_path in directories:
            dir_path.mkdir(parents=True, exist_ok=True)
            created_dirs.add(dir_path)
            log_debug(f"Created directory: {dir_path}")

        return created_dirs


class MetadataExtractor:
    """
    Extracts and saves intermediate metadata during SAP BO migration.

    This class follows the same pattern as the Tableau migrator, saving
    intermediate JSON files to the extracted folder for:
    - Debugging and traceability
    - Manual inspection of conversion process
    - Audit trail of source to target mapping

    OUTPUT FORMAT: Aligned with Tableau migrator for consistency across both tools.
    """

    def __init__(self, extracted_dir: Path):
        """
        Initialize the metadata extractor.

        Args:
            extracted_dir: Directory to save extracted metadata files
        """
        self.extracted_dir = Path(extracted_dir)
        self.extracted_dir.mkdir(parents=True, exist_ok=True)

    def save_source_file(self, source_path: Path) -> Optional[Path]:
        """
        Copy the source file to extracted folder for reference.

        Args:
            source_path: Path to the source file (BLX, DFX, etc.)

        Returns:
            Path to copied file, or None if failed
        """
        try:
            if source_path.exists():
                dest_path = self.extracted_dir / source_path.name
                shutil.copy2(source_path, dest_path)
                log_info(f"Saved source file: {dest_path.name}")
                return dest_path
        except Exception as e:
            log_warning(f"Failed to copy source file: {e}")
        return None

    def save_universe_metadata(self, universe: BoUniverse) -> Path:
        """
        Save universe metadata to JSON.

        Args:
            universe: Parsed SAP BO universe

        Returns:
            Path to saved JSON file
        """
        data = {
            "name": universe.name,
            "description": universe.description,
            "file_type": getattr(universe, "file_type", None),
            "version": getattr(universe, "version", None),
            "created_by": getattr(universe, "created_by", None),
            "modified_date": getattr(universe, "modified_date", None),
            "extraction_timestamp": datetime.now().isoformat(),
            "statistics": {
                "tables_count": len(universe.tables),
                "objects_count": len(universe.objects),
                "joins_count": len(universe.joins),
                "hierarchies_count": len(universe.hierarchies) if universe.hierarchies else 0,
                "filters_count": len(universe.filters) if universe.filters else 0,
            },
        }

        if universe.connection:
            data["connection"] = {
                "name": universe.connection.name,
                "database_type": universe.connection.database_type,
                "server": universe.connection.server,
                "database": universe.connection.database,
                "schema": universe.connection.schema,
            }

        file_path = self.extracted_dir / "model.json"
        self._write_json(file_path, data)
        log_info(f"Saved universe metadata: {file_path.name}")
        return file_path

    def save_connection_metadata(self, connection: BoConnection) -> Path:
        """
        Save connection metadata to JSON.

        Args:
            connection: SAP BO connection information

        Returns:
            Path to saved JSON file
        """
        data = {
            "name": connection.name,
            "database_type": connection.database_type,
            "server": connection.server,
            "database": connection.database,
            "schema": connection.schema,
            "extraction_timestamp": datetime.now().isoformat(),
        }

        file_path = self.extracted_dir / "connection.json"
        self._write_json(file_path, data)
        log_info(f"Saved connection metadata: {file_path.name}")
        return file_path

    def _map_datatype_to_pbi(self, bo_datatype: str) -> str:
        """Map SAP BO data type to Power BI data type string."""
        type_mapping = {
            "varchar": "string",
            "nvarchar": "string",
            "char": "string",
            "text": "string",
            "string": "string",
            "int": "int64",
            "integer": "int64",
            "int32": "int64",
            "int64": "int64",
            "bigint": "int64",
            "smallint": "int64",
            "tinyint": "int64",
            "decimal": "decimal",
            "numeric": "decimal",
            "money": "decimal",
            "float": "double",
            "double": "double",
            "real": "double",
            "date": "dateTime",
            "datetime": "dateTime",
            "timestamp": "dateTime",
            "time": "dateTime",
            "boolean": "boolean",
            "bit": "boolean",
            "binary": "binary",
            "varbinary": "binary",
        }
        return type_mapping.get(bo_datatype.lower() if bo_datatype else "", "string")

    def _get_summarize_by(self, pbi_datatype: str, is_key: bool = False) -> str:
        """Get default summarize by setting based on data type."""
        if is_key:
            return "none"
        if pbi_datatype in ("int64", "decimal", "double"):
            return "sum"
        return "none"

    def save_tables_metadata(
        self,
        tables: list[BoTable],
        objects: list[BoObject] = None,
        connection: BoConnection = None,
    ) -> list[Path]:
        """
        Save table metadata to individual JSON files.
        FORMAT: Aligned with Tableau migrator table JSON structure.

        Args:
            tables: List of SAP BO tables
            objects: List of SAP BO objects (for measures)
            connection: Connection info for partition generation

        Returns:
            List of paths to saved JSON files
        """
        saved_files = []
        objects = objects or []

        # Group objects by their source table
        objects_by_table = {}
        for obj in objects:
            # Extract table name from expression (e.g., "DB.schema.Table.Column")
            if obj.expression:
                parts = obj.expression.split(".")
                if len(parts) >= 3:
                    table_name = parts[-2]  # Table is second to last
                    if table_name not in objects_by_table:
                        objects_by_table[table_name] = []
                    objects_by_table[table_name].append(obj)

        # Save summary file
        summary_data = {
            "tables_count": len(tables),
            "extraction_timestamp": datetime.now().isoformat(),
            "tables": [
                {
                    "name": t.name,
                    "alias": t.alias,
                    "columns_count": len(t.columns),
                }
                for t in tables
            ],
        }
        summary_path = self.extracted_dir / "tables_summary.json"
        self._write_json(summary_path, summary_data)
        saved_files.append(summary_path)

        # Save individual table files in Tableau-aligned format
        for table in tables:
            table_objects = objects_by_table.get(table.name, [])
            table_data = self._create_tableau_aligned_table_json(
                table, table_objects, connection
            )

            safe_name = self._sanitize_filename(table.name)
            file_path = self.extracted_dir / f"table_{safe_name}.json"
            self._write_json(file_path, table_data)
            saved_files.append(file_path)

        log_info(f"Saved {len(tables)} table metadata files")
        return saved_files

    def _create_tableau_aligned_table_json(
        self,
        table: BoTable,
        objects: list[BoObject],
        connection: BoConnection = None,
    ) -> Dict[str, Any]:
        """
        Create table JSON in Tableau-aligned format.

        This matches the structure of Tableau migrator's table_*.json files.
        """
        # Prepare columns in Tableau format
        columns = []
        for col in table.columns:
            pbi_datatype = self._map_datatype_to_pbi(col.data_type)
            col_data = {
                "source_name": col.name,
                "pbi_datatype": pbi_datatype,
                "source_column": col.name,
                "description": col.description or f"Column from {table.name}",
                "format_string": getattr(col, "format", None),
                "is_hidden": False,
                "summarize_by": self._get_summarize_by(pbi_datatype, col.is_key),
                "dataCategory": None,
                "is_calculated": False,
                "is_data_type_inferred": False,
                # SAP BO specific fields (equivalent to Tableau's tableau_name/formula_tableau)
                "bo_name": None,
                "formula_bo": None,
                "relationship_info": None,
            }
            columns.append(col_data)

        # Prepare measures from objects
        measures = []
        calculated_columns = []
        for obj in objects:
            if obj.object_type in ("measure", "indicator"):
                measure_data = {
                    "source_name": obj.name,
                    "expression": obj.expression or "",  # Will be converted to DAX later
                    "description": obj.description or f"Measure from SAP BO: {obj.name}",
                    "format_string": None,
                    "is_hidden": False,
                    # SAP BO specific fields
                    "bo_name": obj.name,
                    "formula_bo": obj.expression,
                }
                measures.append(measure_data)
            elif obj.object_type == "dimension" and obj.expression:
                # Dimensions with expressions become calculated columns
                if any(func in (obj.expression or "").upper() for func in ["YEAR(", "MONTH(", "SUM(", "COUNT(", "AVG("]):
                    calc_col_data = {
                        "source_name": obj.name,
                        "pbi_datatype": self._map_datatype_to_pbi(obj.data_type or "string"),
                        "source_column": obj.expression,
                        "description": obj.description or f"Calculated column from SAP BO: {obj.name}",
                        "format_string": None,
                        "is_hidden": False,
                        "summarize_by": "none",
                        "dataCategory": None,
                        "is_calculated": True,
                        "is_data_type_inferred": False,
                        "bo_name": obj.name,
                        "formula_bo": obj.expression,
                        "relationship_info": None,
                    }
                    calculated_columns.append(calc_col_data)

        # Add calculated columns to columns list
        columns.extend(calculated_columns)

        # Prepare partition (M-query source)
        partitions = []
        if connection:
            partition_data = {
                "name": table.name,
                "source_type": "m",
                "expression": self._generate_mquery_expression(table, connection),
                "mode": "import",
                "metadata": {
                    "table_name": table.name,
                    "column_count": len(table.columns),
                    "server": connection.server,
                    "database": connection.database,
                    "mode": "import",
                    "query_type": "table_specific",
                    "query_parameters": [
                        {
                            "name": qp.name,
                            "prompt_name": qp.prompt_name,
                            "expression": qp.expression,
                        }
                        for qp in getattr(table, "query_parameters", []) or []
                    ],
                },
            }
            partitions.append(partition_data)

        return {
            "source_name": table.name,
            "description": getattr(table, "description", None) or f"Table from SAP BO: {table.name}",
            "is_hidden": False,
            "columns": columns,
            "measures": measures,
            "hierarchies": [],  # SAP BO hierarchies would go here
            "partitions": partitions,
            "annotations": {},
        }

    def _generate_mquery_expression(
        self, table: BoTable, connection: BoConnection
    ) -> str:
        """Generate M-query expression for partition."""
        server = connection.server or "SERVER"
        database = connection.database or "DATABASE"
        schema = table.schema or connection.schema or "dbo"

        return f'''            let
                Source = Sql.Database("{server}", "{database}"),
                Table = Source{{[Schema="{schema}", Item="{table.name}"]}}[Data]
            in
                Table'''

    def save_objects_metadata(self, objects: list[BoObject]) -> Path:
        """
        Save objects (dimensions/measures) metadata to JSON.

        Args:
            objects: List of SAP BO objects

        Returns:
            Path to saved JSON file
        """
        data = {
            "objects_count": len(objects),
            "extraction_timestamp": datetime.now().isoformat(),
            "objects": [],
        }

        for obj in objects:
            obj_data = {
                "name": obj.name,
                "description": obj.description,
                "object_type": obj.object_type,
                "data_type": obj.data_type,
                "expression": obj.expression,
                "folder_path": obj.folder_path,
                "qualification": obj.qualification,
                # Conversion tracking
                "source_formula": obj.expression,
                "converted_dax": None,
                "conversion_status": "pending",
            }
            data["objects"].append(obj_data)

        file_path = self.extracted_dir / "objects.json"
        self._write_json(file_path, data)
        log_info(f"Saved {len(objects)} objects metadata")
        return file_path

    def save_filters_metadata(self, filters: list[BoFilter]) -> Path:
        """Save report filters/prompts metadata to JSON."""
        data = {
            "parameters_count": len(filters),
            "extraction_timestamp": datetime.now().isoformat(),
            "parameters": [
                {
                    "name": filter_def.name,
                    "prompt": filter_def.description,
                    "expression": filter_def.expression,
                    "is_mandatory": filter_def.is_mandatory,
                    "data_type": filter_def.data_type,
                    "default_value": filter_def.default_value,
                    "valid_values": filter_def.valid_values,
                    "allow_multiple": filter_def.allow_multiple,
                }
                for filter_def in filters
            ],
        }

        file_path = self.extracted_dir / "report_parameters.json"
        self._write_json(file_path, data)
        log_info(f"Saved {len(filters)} report parameter definitions")
        return file_path

    def save_joins_metadata(self, joins: list[BoJoin]) -> Path:
        """
        Save joins/relationships metadata to JSON.

        Args:
            joins: List of SAP BO joins

        Returns:
            Path to saved JSON file
        """
        data = {
            "joins_count": len(joins),
            "extraction_timestamp": datetime.now().isoformat(),
            "joins": [
                {
                    "name": j.name,
                    "left_table": j.left_table,
                    "right_table": j.right_table,
                    "left_column": j.left_column,
                    "right_column": j.right_column,
                    "cardinality": j.cardinality,
                    "outer_join_type": getattr(j, "outer_join_type", None),
                }
                for j in joins
            ],
        }

        file_path = self.extracted_dir / "joins.json"
        self._write_json(file_path, data)
        log_info(f"Saved {len(joins)} joins metadata")
        return file_path

    def save_pbi_model_metadata(self, model: PbiModel) -> Path:
        """
        Save converted Power BI model metadata to JSON.

        Args:
            model: Converted Power BI model

        Returns:
            Path to saved JSON file
        """
        data = {
            "name": model.name,
            "description": model.description,
            "culture": model.culture,
            "conversion_timestamp": datetime.now().isoformat(),
            "statistics": {
                "tables_count": len(model.tables),
                "relationships_count": len(model.relationships),
                "measures_count": sum(len(t.measures) for t in model.tables),
                "columns_count": sum(len(t.columns) for t in model.tables),
            },
            "tables": [t.name for t in model.tables],
        }

        file_path = self.extracted_dir / "pbi_model.json"
        self._write_json(file_path, data)
        log_info(f"Saved PBI model metadata: {file_path.name}")
        return file_path

    def save_pbi_tables_metadata(self, tables: list[PbiTable]) -> list[Path]:
        """
        Save converted Power BI tables to individual JSON files.
        FORMAT: Aligned with Tableau migrator.

        Args:
            tables: List of Power BI tables

        Returns:
            List of paths to saved JSON files
        """
        saved_files = []

        for table in tables:
            table_data = {
                "source_name": table.name,
                "description": table.description,
                "is_hidden": table.is_hidden,
                "columns": [
                    {
                        "source_name": col.name,
                        "pbi_datatype": str(col.data_type.value) if hasattr(col.data_type, 'value') else str(col.data_type),
                        "source_column": col.source_column,
                        "expression": getattr(col, "expression", None),
                        "description": col.description,
                        "format_string": col.format_string,
                        "is_hidden": col.is_hidden,
                        "summarize_by": col.summarize_by or "none",
                        "dataCategory": None,
                        "is_calculated": getattr(col, "is_calculated", False),
                        "is_data_type_inferred": False,
                        "bo_name": getattr(col, "bo_name", None),
                        "formula_bo": getattr(col, "formula_bo", None),
                        "relationship_info": None,
                    }
                    for col in table.columns
                ],
                "measures": [
                    {
                        "source_name": m.name,
                        "expression": m.expression,
                        "description": m.description,
                        "format_string": m.format_string,
                        "is_hidden": getattr(m, 'is_hidden', False),
                        "bo_name": m.name,
                        "formula_bo": m.expression,  # Original would be stored elsewhere
                    }
                    for m in table.measures
                ],
                "hierarchies": [],
                "partitions": [
                    {
                        "name": p.name,
                        "source_type": p.source_type,
                        "expression": p.source,
                        "mode": p.mode,
                        "metadata": {
                            "table_name": table.name,
                            "column_count": len(table.columns),
                            "mode": p.mode,
                        },
                    }
                    for p in table.partitions
                ],
                "annotations": {},
            }

            safe_name = self._sanitize_filename(table.name)
            file_path = self.extracted_dir / f"table_{safe_name}.json"
            self._write_json(file_path, table_data)
            saved_files.append(file_path)

        log_info(f"Saved {len(tables)} PBI table metadata files")
        return saved_files

    def save_pbi_relationships_metadata(
        self, relationships: list[PbiRelationship]
    ) -> Path:
        """
        Save converted Power BI relationships to JSON.

        Args:
            relationships: List of Power BI relationships

        Returns:
            Path to saved JSON file
        """
        data = {
            "relationships_count": len(relationships),
            "conversion_timestamp": datetime.now().isoformat(),
            "relationships": [
                {
                    "name": r.name,
                    "from_table": r.from_table,
                    "from_column": r.from_column,
                    "to_table": r.to_table,
                    "to_column": r.to_column,
                    "cardinality": str(r.cardinality.value) if hasattr(r.cardinality, 'value') else str(r.cardinality),
                    "cross_filter_direction": str(r.cross_filter_direction.value) if hasattr(r.cross_filter_direction, 'value') else str(r.cross_filter_direction),
                    "is_active": r.is_active,
                }
                for r in relationships
            ],
        }

        file_path = self.extracted_dir / "relationships.json"
        self._write_json(file_path, data)
        log_info(f"Saved {len(relationships)} relationships metadata")
        return file_path

    def _is_actual_calculation(self, expression: str) -> bool:
        """
        Determine if an expression is an actual calculation vs simple column reference.

        Simple column references follow pattern: Database.Schema.Table.Column
        Actual calculations contain functions, operators, or complex expressions.

        Args:
            expression: The SAP BO expression to analyze

        Returns:
            True if expression is an actual calculation needing conversion
        """
        return is_actual_calculation(expression)

    def save_conversion_mapping(
        self,
        source_objects: list[BoObject],
        converted_calculations: list[dict],
    ) -> Path:
        """
        Save mapping between source BO objects and converted DAX measures.
        FORMAT: Aligned with Tableau's calculations.json structure.

        IMPORTANT: Only includes actual calculations (with functions/operators),
        NOT simple column references like Database.Schema.Table.Column.

        Args:
            source_objects: Original SAP BO objects
            converted_calculations: Converted measures/columns with DAX expressions

        Returns:
            Path to saved JSON file
        """
        def normalize_expression(expression: Optional[str]) -> str:
            return " ".join((expression or "").split())

        def next_unused(
            bucket: dict[Any, list[dict[str, Any]]],
            key: Any,
            used_ids: set[int],
        ) -> dict[str, Any]:
            if key not in bucket:
                return {}

            candidates = bucket[key]
            while candidates and id(candidates[0]) in used_ids:
                candidates.pop(0)

            if not candidates:
                return {}

            converted = candidates.pop(0)
            used_ids.add(id(converted))
            return converted

        # Match by original BO name + formula first so repeated captions map accurately.
        converted_by_name_formula: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        converted_by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
        converted_by_pbi_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for converted in converted_calculations:
            bo_name = (converted.get("bo_name") or "").casefold()
            pbi_name = (converted.get("name") or "").casefold()
            formula_bo = normalize_expression(converted.get("formula_bo"))

            if bo_name and formula_bo:
                converted_by_name_formula[(bo_name, formula_bo)].append(converted)
            if bo_name:
                converted_by_name[bo_name].append(converted)
            if pbi_name:
                converted_by_pbi_name[pbi_name].append(converted)

        used_converted_ids: set[int] = set()

        # Determine formula type mapping
        def get_formula_type(obj_type: str) -> str:
            if obj_type in ("measure", "indicator"):
                return "measure"
            elif obj_type == "dimension":
                return "calculated_column"
            return "calculated_column"

        data = {
            "calculations": [],
        }

        skipped_count = 0
        for obj in source_objects:
            # Only include actual calculations, not simple column references
            if not self._is_actual_calculation(obj.expression):
                skipped_count += 1
                continue

            obj_name_key = (obj.name or "").casefold()
            obj_formula_key = normalize_expression(obj.expression)

            converted = next_unused(
                converted_by_name_formula,
                (obj_name_key, obj_formula_key),
                used_converted_ids,
            )
            if not converted:
                converted = next_unused(converted_by_name, obj_name_key, used_converted_ids)
            if not converted:
                converted = next_unused(converted_by_pbi_name, obj_name_key, used_converted_ids)

            formula_type = converted.get("formula_type", get_formula_type(obj.object_type))
            summarize_by = "sum" if formula_type == "measure" else "none"

            calc_data = {
                # Aligned with Tableau's calculations.json structure
                "TableName": converted.get("table_name", ""),
                "FormulaCaptionBO": obj.name,  # Equivalent to FormulaCaptionTableau
                "BOName": obj.name,            # Equivalent to TableauName
                "FormulaBO": obj.expression or "",  # Equivalent to FormulaTableau
                "FormulaTypeBO": formula_type,  # Equivalent to FormulaTypeTableau
                "PowerBIName": converted.get("name", obj.name),
                "FormulaDax": converted.get("expression", ""),
                "Status": "converted" if converted else "pending",
                "DataType": self._map_datatype_to_pbi(obj.data_type or "string"),
                "SummarizeBy": summarize_by,
                # SAP BO specific
                "FolderPath": obj.folder_path,
            }
            data["calculations"].append(calc_data)

        file_path = self.extracted_dir / "calculations.json"
        self._write_json(file_path, data)
        log_info(f"Saved conversion mapping: {len(data['calculations'])} calculations ({skipped_count} simple column refs skipped)")
        return file_path

    def save_config(self, settings: dict) -> Path:
        """
        Save migration configuration settings.

        Args:
            settings: Migration settings dictionary

        Returns:
            Path to saved JSON file
        """
        data = {
            "extraction_timestamp": datetime.now().isoformat(),
            **settings,
        }

        file_path = self.extracted_dir / "config.json"
        self._write_json(file_path, data)
        log_info(f"Saved config: {file_path.name}")
        return file_path

    def save_migration_summary(self, summary: dict[str, Any]) -> tuple[Path, Path]:
        """
        Save a high-level migration summary as JSON and Markdown.

        The summary is written to the migration output root so it is easy to
        locate alongside compile and validation reports.
        """
        output_dir = self.extracted_dir.parent
        json_path = output_dir / "MIGRATION_SUMMARY.json"
        markdown_path = output_dir / "MIGRATION_SUMMARY.md"

        self._write_json(json_path, summary)
        markdown_path.write_text(
            self._format_migration_summary_markdown(summary),
            encoding="utf-8",
        )
        log_info(f"Saved migration summary: {json_path.name}, {markdown_path.name}")
        return json_path, markdown_path

    def _write_json(self, file_path: Path, data: Any) -> None:
        """Write data to JSON file with pretty formatting."""
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False, default=str)

    @staticmethod
    def _format_migration_summary_markdown(summary: dict[str, Any]) -> str:
        """Render a concise markdown summary for quick inspection."""
        migration = summary.get("migration", {})
        source = summary.get("source", {})
        relationships = summary.get("relationships", {})
        output = summary.get("output", {})
        calculations = summary.get("calculations", {})
        validations = summary.get("validations", {})
        issues = summary.get("issues", {})

        lines = [
            "# SAP BO Migration Summary",
            "",
            f"**Generated:** {summary.get('generated_at', '')}",
            f"**Universe:** {migration.get('universe_name', '')}",
            f"**Source File:** `{migration.get('source_file', '')}`",
            f"**Source Type:** {migration.get('source_type', '')}",
            f"**Status:** {'SUCCESS' if migration.get('success') else 'FAILED'}",
            f"**Duration:** {migration.get('duration_seconds', 0)}s",
            "",
            "## Source",
            "",
            f"- Tables: {source.get('tables', 0)}",
            f"- Columns: {source.get('columns', 0)}",
            f"- Objects: {source.get('objects', 0)}",
            f"- Joins: {source.get('joins', 0)}",
            f"- Actual Calculations: {source.get('actual_calculations', 0)}",
            "",
            "## Relationships",
            "",
            f"- Raw Joins Extracted: {relationships.get('raw_joins', 0)}",
            f"- Power BI Relationships: {relationships.get('power_bi_relationships', 0)}",
            f"- Joins Notes Available: {'Yes' if relationships.get('joins_notes_available') else 'No'}",
            "",
            "## Output",
            "",
            f"- Tables: {output.get('tables', 0)}",
            f"- Columns: {output.get('columns', 0)}",
            f"- Measures: {output.get('measures', 0)}",
            f"- Relationships: {output.get('relationships', 0)}",
            f"- Generated Files: {output.get('generated_files_count', 0)}",
            f"- Synced Calculation Tables: {output.get('synced_tables_count', 0)}",
            f"- Synced Calculations: {output.get('synced_calculations_count', 0)}",
            f"- Unmapped Calculations: {output.get('unmapped_calculations_count', 0)}",
            "",
            "## Calculations",
            "",
            f"- Converted Total: {calculations.get('converted_total', 0)}",
            f"- Measures: {calculations.get('converted_measures', 0)}",
            f"- Calculated Columns: {calculations.get('converted_columns', 0)}",
            f"- AI Converted: {calculations.get('ai_converted', 0)}",
            f"- Rule-based Converted: {calculations.get('rule_based_converted', 0)}",
            f"- Depends on Measures: {calculations.get('depends_on_measures', 0)}",
            "",
        ]

        if validations:
            lines.extend(
                [
                    "## Validation",
                    "",
                ]
            )

            dax = validations.get("dax", {})
            if dax:
                lines.extend(
                    [
                        "### DAX",
                        "",
                        f"- Status: {dax.get('status', 'unknown')}",
                        f"- Checked: {dax.get('checked', 0)}",
                        f"- Valid: {dax.get('valid', 0)}",
                        f"- Invalid: {dax.get('invalid', 0)}",
                        f"- Errors: {dax.get('errors', 0)}",
                        "",
                    ]
                )

            tmdl = validations.get("tmdl", {})
            if tmdl:
                lines.extend(
                    [
                        "### TMDL",
                        "",
                        f"- Status: {tmdl.get('status', 'unknown')}",
                        f"- Files Checked: {tmdl.get('files_checked', 0)}",
                        f"- Errors: {tmdl.get('errors', 0)}",
                        f"- Warnings: {tmdl.get('warnings', 0)}",
                        "",
                    ]
                )

        lines.extend(
            [
            "## Issues",
            "",
            f"- Warnings: {issues.get('warnings_count', 0)}",
            f"- Errors: {issues.get('errors_count', 0)}",
            "",
            ]
        )

        warnings = issues.get("warnings", [])
        if warnings:
            lines.extend(["### Warnings", ""])
            for warning in warnings[:10]:
                lines.append(f"- {warning.get('message', '')}")
            lines.append("")

        errors = issues.get("errors", [])
        if errors:
            lines.extend(["### Errors", ""])
            for error in errors[:10]:
                lines.append(f"- {error.get('message', '')}")
            lines.append("")

        report_paths = summary.get("report_paths", {})
        if report_paths:
            lines.extend(["## Artifact Paths", ""])
            for label, path in sorted(report_paths.items()):
                lines.append(f"- {label}: `{path}`")
            lines.append("")

        return "\n".join(lines).rstrip() + "\n"

    @staticmethod
    def _sanitize_filename(name: str) -> str:
        """Sanitize a name for use as a filename."""
        invalid_chars = '<>:"/\\|?*'
        result = name
        for char in invalid_chars:
            result = result.replace(char, "_")
        return result
