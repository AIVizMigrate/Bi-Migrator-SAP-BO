"""
TMDL Generator for Power BI model output.

Generates TMDL (Tabular Model Definition Language) files from
converted SAP BO universe models.
"""

import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict, Any, List

from ..models import (
    PbiModel,
    PbiTable,
    PbiRelationship,
    PbiColumn,
    PbiMeasure,
    PbiExpression,
)
from ..common.log_utils import log_info, log_debug, log_warning
from .template_engine import TemplateEngine


class TmdlGenerator:
    """
    Generates TMDL output files for Power BI.

    Creates the directory structure and TMDL files following
    Power BI's expected pbit format for compilation.
    """

    def __init__(
        self,
        template_dir: Optional[str] = None,
        output_encoding: str = "utf-8",
    ):
        """
        Initialize the TMDL generator.

        Args:
            template_dir: Directory containing templates.
                         Defaults to package templates directory.
            output_encoding: Encoding for output files.
        """
        if template_dir is None:
            # Use package templates directory
            template_dir = str(
                Path(__file__).parent.parent / "templates"
            )

        self.template_dir = template_dir
        self.output_encoding = output_encoding

        # Initialize template engine
        self.template_engine = TemplateEngine(template_dir)

    def _has_special_chars(self, name: str) -> bool:
        """Check if name has spaces or special characters requiring quoting."""
        return bool(re.search(r'[^a-zA-Z0-9_]', name))

    def _format_partition_expression(self, expression: str) -> str:
        """Format M code expression with proper TMDL indentation."""
        if not expression:
            return ""

        # Normalize tabs to spaces
        expr = expression.replace('\t', '        ')

        # Split into lines and add proper indentation (12 spaces = 3 tabs)
        lines = expr.split('\n')
        indented_lines = []
        for line in lines:
            stripped = line.lstrip()
            if stripped:
                indented_lines.append('            ' + stripped)
            else:
                indented_lines.append('')

        return '\n'.join(indented_lines)

    def _prepare_table_context(self, table: PbiTable) -> Dict[str, Any]:
        """Prepare context data for table template (Handlebars format)."""
        # Prepare columns
        columns_data = []
        for col in table.columns:
            is_calculated = getattr(col, 'is_calculated', False)
            summarize_by = col.summarize_by
            if hasattr(summarize_by, "value"):
                summarize_by = summarize_by.value
            elif summarize_by is None:
                summarize_by = "none"
            col_data = {
                'source_name': col.name,
                'datatype': col.data_type.value.lower() if hasattr(col.data_type, 'value') else str(col.data_type).lower(),
                'summarize_by': summarize_by or 'none',
                'source_column': (getattr(col, 'expression', None) if is_calculated else None) or col.source_column or col.name,
                'is_calculated': is_calculated,
                'format_string': col.format_string,
                'is_hidden': col.is_hidden,
                'data_category': getattr(col, 'data_category', None),
                'is_data_type_inferred': getattr(col, 'is_data_type_inferred', False),
                'relationship_info': getattr(col, 'relationship_info', None),
                'annotations': getattr(col, 'annotations', {}) or {}
            }
            columns_data.append(col_data)

        # Prepare measures
        measures_data = []
        for measure in table.measures:
            measure_data = {
                'source_name': measure.name,
                'expression': measure.expression,
                'format_string': measure.format_string,
                'is_hidden': measure.is_hidden
            }
            measures_data.append(measure_data)

        # Prepare hierarchies (if any)
        hierarchies_data = []
        if hasattr(table, 'hierarchies') and table.hierarchies:
            for hierarchy in table.hierarchies:
                levels_data = []
                for level in hierarchy.levels:
                    levels_data.append({
                        'name': level.name,
                        'column_name': level.column_name,
                        'ordinal': getattr(level, 'ordinal', None)
                    })
                hierarchies_data.append({
                    'name': hierarchy.name,
                    'is_hidden': getattr(hierarchy, 'is_hidden', False),
                    'levels': levels_data
                })

        # Prepare partitions
        partitions_data = []
        for partition in table.partitions:
            partition_data = {
                'name': partition.name,
                'source_type': partition.source_type,
                'mode': partition.mode or 'import',
                'expression': self._format_partition_expression(partition.source)
            }
            partitions_data.append(partition_data)

        return {
            'source_name': table.name,
            'has_spaces_or_special_chars': self._has_special_chars(table.name),
            'is_hidden': table.is_hidden,
            'columns': columns_data,
            'measures': measures_data,
            'hierarchies': hierarchies_data,
            'partitions': partitions_data,
            'has_widget_serialization': False
        }

    def _prepare_model_context(self, model: PbiModel) -> Dict[str, Any]:
        """Prepare context data for model template (Jinja2 format)."""
        return {
            'default_culture': model.culture or 'en-US',
            'time_intelligence_enabled': '0',
            'desktop_version': '2.141.1253.0 (25.03)',
            'tables': [table.name for table in model.tables]
        }

    def _prepare_relationship_context(self, relationships: List[PbiRelationship]) -> Dict[str, Any]:
        """Prepare context data for relationship template (Jinja2 format)."""
        rel_data = []
        for rel in relationships:
            # Determine cross filtering behavior
            cross_filter = 'OneDirection'
            if hasattr(rel, 'cross_filter_direction'):
                if hasattr(rel.cross_filter_direction, 'value'):
                    cross_filter = 'BothDirections' if rel.cross_filter_direction.value == 'both' else 'OneDirection'
                elif rel.cross_filter_direction == 'both':
                    cross_filter = 'BothDirections'

            rel_data.append({
                'id': rel.name or str(uuid.uuid4()),
                'from_table': rel.from_table,
                'from_column': rel.from_column,
                'to_table': rel.to_table,
                'to_column': rel.to_column,
                'cross_filtering_behavior': cross_filter,
                'cardinality_type': 'fromCardinality',
                'cardinality_value': 'many',
                'is_active': rel.is_active if hasattr(rel, 'is_active') else True,
                'join_on_date_behavior': None
            })

        return {'relationships': rel_data}

    def _prepare_expression_context(self, expressions: List[PbiExpression]) -> Dict[str, Any]:
        """Prepare context data for expressions.tmdl."""
        expression_data = []
        for expression in expressions:
            expression_data.append(
                {
                    "name": expression.name,
                    "expression": expression.expression,
                    "description": expression.description,
                    "is_parameter_query": expression.is_parameter_query,
                    "expression_identifier": expression.expression_identifier,
                    "pq_type": expression.pq_type,
                    "parameter_values_column": expression.parameter_values_column,
                    "result_type": expression.result_type or "Text",
                }
            )
        return {"expressions": expression_data}

    def _prepare_database_context(self, model: PbiModel) -> Dict[str, Any]:
        """Prepare context data for database template (Jinja2 format)."""
        return {
            'name': 'Model',
            'compatibility_level': 1550
        }

    def _prepare_culture_context(self, culture: str) -> Dict[str, Any]:
        """Prepare context data for culture template (Jinja2 format)."""
        return {
            'culture': culture,
            'version': '1.0.0'
        }

    def generate(
        self,
        model: PbiModel,
        output_dir: str,
    ) -> list[str]:
        """
        Generate TMDL files for a Power BI model.

        Args:
            model: Power BI model to generate
            output_dir: Output directory for TMDL files

        Returns:
            List of generated file paths
        """
        log_info(f"Generating TMDL output to: {output_dir}")

        generated_files = []
        output_path = Path(output_dir)
        pbit_path = output_path / "pbit"

        # Create directory structure
        self._create_directory_structure(pbit_path, model.name)

        # Generate pbit root files
        generated_files.extend(self._generate_pbit_root_files(pbit_path, model))

        # Generate database.tmdl
        db_file = self._generate_database_file(model, pbit_path)
        if db_file:
            generated_files.append(db_file)

        # Generate model.tmdl
        model_file = self._generate_model_file(model, pbit_path)
        if model_file:
            generated_files.append(model_file)

        # Generate culture file
        culture_file = self._generate_culture_file(pbit_path, model)
        if culture_file:
            generated_files.append(culture_file)

        # Generate table files
        for table in model.tables:
            table_file = self._generate_table_file(table, pbit_path, model.name)
            if table_file:
                generated_files.append(table_file)

        # Generate expressions.tmdl for Power Query parameters
        expressions_path = pbit_path / "Model" / "expressions.tmdl"
        if model.expressions:
            expressions_file = self._generate_expressions_file(model.expressions, pbit_path)
            if expressions_file:
                generated_files.append(expressions_file)
        elif expressions_path.exists():
            expressions_path.unlink()
            log_info("Removed stale expressions.tmdl (no expressions in model)")

        # Generate relationships file (or clean up stale one)
        rel_path = pbit_path / "Model" / "relationships.tmdl"
        if model.relationships:
            rel_file = self._generate_relationships_file(
                model.relationships, pbit_path, model.name
            )
            if rel_file:
                generated_files.append(rel_file)
        elif rel_path.exists():
            rel_path.unlink()
            log_info("Removed stale relationships.tmdl (no relationships in model)")

        # Generate report files
        generated_files.extend(self._generate_report_files(pbit_path, model))

        log_info(f"Generated {len(generated_files)} TMDL files")
        return generated_files

    def _create_directory_structure(
        self,
        pbit_path: Path,
        model_name: str,
    ) -> None:
        """Create the pbit directory structure."""
        dirs = [
            pbit_path,
            pbit_path / "Model",
            pbit_path / "Model" / "tables",
            pbit_path / "Model" / "cultures",
            pbit_path / "Report",
            pbit_path / "Report" / "sections",
        ]

        for dir_path in dirs:
            dir_path.mkdir(parents=True, exist_ok=True)
            log_debug(f"Created directory: {dir_path}")

    def _generate_pbit_root_files(
        self,
        pbit_path: Path,
        model: PbiModel,
    ) -> list[str]:
        """Generate pbit root files."""
        generated = []
        now = datetime.now().isoformat()

        # Generate .pbixproj.json
        try:
            if self.template_engine.has_template('pbixproj'):
                content = self.template_engine.render('pbixproj', {
                    'version': '1.0',
                    'created': now,
                    'lastModified': now,
                })
                file_path = pbit_path / ".pbixproj.json"
                file_path.write_text(content, encoding=self.output_encoding)
                generated.append(str(file_path))
        except Exception as e:
            log_warning(f"Failed to generate .pbixproj.json: {e}")

        # Generate DiagramLayout.json
        try:
            if self.template_engine.has_template('diagram_layout'):
                nodes = []
                for i, table in enumerate(model.tables):
                    nodes.append({
                        'location': {
                            'x': (i % 4) * 250,
                            'y': (i // 4) * 250,
                        },
                        'nodeIndex': str(i),
                        'nodeLineageTag': table.lineage_tag,
                        'size': {
                            'height': 200,
                            'width': 200,
                        },
                        'zIndex': i,
                    })
                content = self.template_engine.render('diagram_layout', {'version': '1.0', 'nodes': nodes})
                file_path = pbit_path / "DiagramLayout.json"
                file_path.write_text(content, encoding=self.output_encoding)
                generated.append(str(file_path))
        except Exception as e:
            log_warning(f"Failed to generate DiagramLayout.json: {e}")

        # Generate ReportMetadata.json
        try:
            if self.template_engine.has_template('report_metadata'):
                content = self.template_engine.render('report_metadata', {})
                file_path = pbit_path / "ReportMetadata.json"
                file_path.write_text(content, encoding=self.output_encoding)
                generated.append(str(file_path))
        except Exception as e:
            log_warning(f"Failed to generate ReportMetadata.json: {e}")

        # Generate ReportSettings.json
        try:
            if self.template_engine.has_template('report_settings'):
                content = self.template_engine.render('report_settings', {})
                file_path = pbit_path / "ReportSettings.json"
                file_path.write_text(content, encoding=self.output_encoding)
                generated.append(str(file_path))
        except Exception as e:
            log_warning(f"Failed to generate ReportSettings.json: {e}")

        # Copy/generate Version.txt
        try:
            version_src = Path(self.template_dir) / "version.txt"
            version_dst = pbit_path / "Version.txt"
            if version_src.exists():
                shutil.copy(version_src, version_dst)
            else:
                version_dst.write_text("1.28\n", encoding=self.output_encoding)
            generated.append(str(version_dst))
        except Exception as e:
            log_warning(f"Failed to generate Version.txt: {e}")

        return generated

    def _generate_database_file(
        self,
        model: PbiModel,
        pbit_path: Path,
    ) -> Optional[str]:
        """Generate the database.tmdl file."""
        try:
            context = self._prepare_database_context(model)
            content = self.template_engine.render('database', context)

            file_path = pbit_path / "Model" / "database.tmdl"
            file_path.write_text(content, encoding=self.output_encoding)

            log_debug(f"Generated: {file_path}")
            return str(file_path)

        except Exception as e:
            log_warning(f"Failed to generate database.tmdl: {e}")
            return None

    def _generate_model_file(
        self,
        model: PbiModel,
        pbit_path: Path,
    ) -> Optional[str]:
        """Generate the model.tmdl file."""
        try:
            context = self._prepare_model_context(model)
            content = self.template_engine.render('model', context)

            file_path = pbit_path / "Model" / "model.tmdl"
            file_path.write_text(content, encoding=self.output_encoding)

            log_debug(f"Generated: {file_path}")
            return str(file_path)

        except Exception as e:
            log_warning(f"Failed to generate model.tmdl: {e}")
            return None

    def _generate_culture_file(
        self,
        pbit_path: Path,
        model: PbiModel,
    ) -> Optional[str]:
        """Generate the culture TMDL file."""
        try:
            culture = model.culture or 'en-US'
            context = self._prepare_culture_context(culture)
            content = self.template_engine.render('culture', context)

            file_path = pbit_path / "Model" / "cultures" / f"{culture}.tmdl"
            file_path.write_text(content, encoding=self.output_encoding)

            log_debug(f"Generated: {file_path}")
            return str(file_path)

        except Exception as e:
            log_warning(f"Failed to generate culture file: {e}")
            return None

    def _generate_table_file(
        self,
        table: PbiTable,
        pbit_path: Path,
        model_name: str,
    ) -> Optional[str]:
        """Generate a table TMDL file."""
        try:
            context = self._prepare_table_context(table)
            content = self.template_engine.render('table', context)

            # Sanitize table name for filename
            safe_name = self._sanitize_filename(table.name)
            file_path = pbit_path / "Model" / "tables" / f"{safe_name}.tmdl"
            file_path.write_text(content, encoding=self.output_encoding)

            log_debug(f"Generated: {file_path}")
            return str(file_path)

        except Exception as e:
            log_warning(f"Failed to generate table file for {table.name}: {e}")
            return None

    def _generate_relationships_file(
        self,
        relationships: list[PbiRelationship],
        pbit_path: Path,
        model_name: str,
    ) -> Optional[str]:
        """Generate the relationships TMDL file."""
        try:
            context = self._prepare_relationship_context(relationships)
            content = self.template_engine.render('relationship', context)

            file_path = pbit_path / "Model" / "relationships.tmdl"
            file_path.write_text(content, encoding=self.output_encoding)

            log_debug(f"Generated: {file_path}")
            return str(file_path)

        except Exception as e:
            log_warning(f"Failed to generate relationships file: {e}")
            return None

    def _generate_expressions_file(
        self,
        expressions: list[PbiExpression],
        pbit_path: Path,
    ) -> Optional[str]:
        """Generate expressions.tmdl for Power Query parameters."""
        try:
            context = self._prepare_expression_context(expressions)
            content = self.template_engine.render("expressions", context)

            file_path = pbit_path / "Model" / "expressions.tmdl"
            file_path.write_text(content, encoding=self.output_encoding)

            log_debug(f"Generated: {file_path}")
            return str(file_path)
        except Exception as e:
            log_warning(f"Failed to generate expressions file: {e}")
            return None

    def _generate_report_files(
        self,
        pbit_path: Path,
        model: PbiModel,
    ) -> list[str]:
        """Generate Report folder files."""
        generated = []

        # Generate Report/config.json
        try:
            if self.template_engine.has_template('config'):
                content = self.template_engine.render('config', {})
                file_path = pbit_path / "Report" / "config.json"
                file_path.write_text(content, encoding=self.output_encoding)
                generated.append(str(file_path))
        except Exception as e:
            log_warning(f"Failed to generate Report/config.json: {e}")

        # Generate Report/report.json
        try:
            if self.template_engine.has_template('report'):
                content = self.template_engine.render('report', {})
                file_path = pbit_path / "Report" / "report.json"
                file_path.write_text(content, encoding=self.output_encoding)
                generated.append(str(file_path))
        except Exception as e:
            log_warning(f"Failed to generate Report/report.json: {e}")

        return generated

    @staticmethod
    def _sanitize_filename(name: str) -> str:
        """Sanitize a name for use as a filename."""
        invalid_chars = '<>:"/\\|?*'
        result = name
        for char in invalid_chars:
            result = result.replace(char, '_')
        return result

    def generate_single_table(
        self,
        table: PbiTable,
    ) -> str:
        """Generate TMDL content for a single table."""
        try:
            context = self._prepare_table_context(table)
            return self.template_engine.render('table', context)
        except Exception as e:
            log_warning(f"Failed to generate table preview: {e}")
            return f"// Error generating table: {e}"

    def generate_single_measure(
        self,
        measure: PbiMeasure,
        table_name: str,
    ) -> str:
        """Generate TMDL content for a single measure."""
        return f"measure '{measure.name}' = ```\n        {measure.expression}\n```"
