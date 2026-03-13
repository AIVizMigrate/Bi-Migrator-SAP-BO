"""
Model Generator for SAP BO to Power BI conversion.

Orchestrates the conversion from parsed SAP BO universe to Power BI model.
"""

import re
from typing import Optional, TYPE_CHECKING

from ..models import (
    BoUniverse,
    PbiModel,
    PbiExpression,
    PbiTable,
    PbiRelationship,
    MigrationWarning,
)
from ..converters import (
    ExpressionConverter,
    JoinConverter,
)
from ..converters.calculation_converter import CalculationConverter, CalculationInfo
from ..converters.dependency_resolver import DependencyResolver
from ..common.log_utils import log_info, log_debug, log_warning
from ..common.deduplication import deduplicate_measures_for_table
from ..common.websocket_client import logging_helper
from ..helpers.calculation_classifier import CalculationType
from ..parsers.column_parser_calculated import CalculatedFieldParser
from .table_generator import TableGenerator

if TYPE_CHECKING:
    from ..converters import DaxApiClient


class ModelGenerator:
    """
    Generates a Power BI model from a parsed SAP BO universe.

    Coordinates the conversion of all universe components.
    """

    def __init__(
        self,
        llm_client: Optional[object] = None,
        config: Optional[dict] = None,
        dax_api_client: Optional["DaxApiClient"] = None,
    ):
        """
        Initialize the model generator.

        Args:
            llm_client: Optional LLM client for complex conversions
            config: Optional configuration dictionary
            dax_api_client: Optional DAX API client for AI-powered conversion
        """
        self.llm_client = llm_client
        self.config = config or {}
        self.dax_api_client = dax_api_client

        # Initialize converters - pass use_dax_api flag to expression converter
        converter_config = config.get("converter", {}) if config else {}
        if config and config.get("use_dax_api"):
            converter_config["use_dax_api"] = True

        self.expression_converter = ExpressionConverter(
            llm_client=llm_client,
            config=converter_config,
            dax_api_client=dax_api_client,
        )
        self.join_converter = JoinConverter()
        self.table_generator = TableGenerator(
            expression_converter=self.expression_converter,
            config=config,
        )
        self.calculation_converter = CalculationConverter(
            config=converter_config,
            expression_converter=self.expression_converter,
        )
        self.calculated_field_parser = CalculatedFieldParser()

        # Track warnings during generation
        self.warnings: list[MigrationWarning] = []
        self.converted_calculations: list[dict] = []

    def generate(
        self,
        universe: BoUniverse,
        model_name: Optional[str] = None,
    ) -> PbiModel:
        """
        Generate a Power BI model from a SAP BO universe.

        Args:
            universe: Parsed SAP BO universe
            model_name: Optional name for the PBI model.
                       Defaults to universe name.

        Returns:
            Power BI model definition
        """
        self.warnings = []
        self.converted_calculations = []

        name = model_name or universe.name
        log_info(f"Generating Power BI model: {name}")

        # Generate tables from universe tables and business objects
        tables, expressions = self._generate_tables(universe)

        # Skip relationships for now - binary UNV joins use SQL aliases
        # that don't map to actual table names, causing TMDL deserialization
        # failures. Raw join data is saved to joins_notes.txt in the output.
        relationships = []
        if universe.joins:
            log_info(
                f"Skipping {len(universe.joins)} joins (alias resolution not yet supported). "
                f"Raw join data saved to joins_notes.txt"
            )

        # Create the model
        model = PbiModel(
            name=name,
            tables=tables,
            relationships=relationships,
            expressions=expressions,
            description=universe.description or f"Migrated from SAP BO universe: {universe.name}",
        )

        log_info(
            f"Generated model with {len(tables)} tables, "
            f"{len(relationships)} relationships"
        )

        return model

    def _generate_tables(self, universe: BoUniverse) -> tuple[list[PbiTable], list[PbiExpression]]:
        """
        Generate Power BI tables from universe components.

        Tables are generated from:
        1. Universe data foundation tables
        2. Business objects (as measures added to their source tables)
        """
        tables = []
        table_name_map = {}  # Map BO table names to PBI tables
        expressions: list[PbiExpression] = []

        # Generate tables from data foundation
        log_debug(f"Generating {len(universe.tables)} tables from data foundation")

        for bo_table in universe.tables:
            try:
                pbi_table = self.table_generator.generate_from_bo_table(
                    bo_table,
                    universe.connection,
                    universe.filters,
                )
                tables.append(pbi_table)
                table_name_map[bo_table.name.lower()] = pbi_table
            except Exception as e:
                log_warning(f"Failed to generate table {bo_table.name}: {e}")
                self.warnings.append(
                    MigrationWarning(
                        code="TABLE_CONVERSION_FAILED",
                        message=f"Table conversion failed: {str(e)}",
                        source_object=bo_table.name,
                        details="Review source table structure",
                    )
                )

        # Add semantic calculations to their source tables.
        self._add_calculations_to_tables(universe, tables, table_name_map)

        parameter_tables = self.table_generator.generate_parameter_tables(universe.filters)
        if parameter_tables:
            log_debug(f"Generated {len(parameter_tables)} parameter tables from report filters")
            tables.extend(parameter_tables)

        expressions = self.table_generator.generate_parameter_expressions(universe.filters)
        if expressions:
            log_debug(f"Generated {len(expressions)} Power Query parameter expressions")

        return tables, expressions

    def _add_calculations_to_tables(
        self,
        universe: BoUniverse,
        tables: list[PbiTable],
        table_name_map: dict,
    ) -> None:
        """
        Add semantic calculations to their source tables.

        Dimension/detail objects with real formula logic become calculated columns.
        Measure/indicator objects, or formulas that require filter context, become
        measures. Semantic aliases that only point at a base column are skipped.
        """
        calculation_entries = self._build_calculation_entries(
            universe,
            tables,
            table_name_map,
        )
        if not calculation_entries:
            return

        total_calculations = len(calculation_entries)
        log_debug(f"Found {total_calculations} actual calculations to convert")
        rename_events: list[dict] = []

        for conversion_index, entry in enumerate(calculation_entries, start=1):
            obj = entry["object"]
            target_table = entry["target_table"]
            role = entry["role"]
            try:
                conversion_progress = 50 + int((conversion_index / total_calculations) * 25)
                step_name = "measure_conversion" if role == "measure" else "column_conversion"
                calc_info = CalculationInfo(
                    formula=obj.expression,
                    caption=entry["powerbi_name"],
                    datatype=obj.data_type,
                    role=role,
                    internal_name=entry["internal_name"],
                    is_measure=(role == "measure"),
                )
                dax_expression, dependency_info = self.calculation_converter.convert_to_dax_with_dependencies(
                    calc_info=calc_info,
                    table_name=target_table.name,
                )
                used_ai = bool(dependency_info.get("used_ai"))
                if role == "measure":
                    converted_object = self.table_generator.build_measure_from_dax(obj, dax_expression)
                    converted_object.name = entry["powerbi_name"]
                else:
                    converted_object = self.table_generator.build_calculated_column_from_dax(obj, dax_expression)
                    converted_object.name = entry["powerbi_name"]

                conversion_method = "AI" if used_ai else "rule-based"
                logging_helper(
                    f"Calculation {conversion_index}/{total_calculations} - '{obj.name}' being converted using {conversion_method}",
                    progress=conversion_progress,
                    step_name=step_name,
                    phase="conversion",
                    options={
                        "calculation_name": obj.name,
                        "calculation_index": conversion_index,
                        "total_calculations": total_calculations,
                        "conversion_method": conversion_method,
                        "formula_type": role,
                        "table_name": target_table.name,
                    },
                )

                if not converted_object:
                    continue

                if role == "measure":
                    target_table.measures.append(converted_object)
                    log_debug(f"Added measure '{converted_object.name}' to table '{target_table.name}'")
                else:
                    original_name = converted_object.name
                    converted_object.name = self._unique_column_name(target_table, converted_object.name)
                    if converted_object.name != original_name:
                        rename_events.append({
                            "kind": "column_rename",
                            "table_name": target_table.name,
                            "old_name": original_name,
                            "new_name": converted_object.name,
                        })
                    target_table.columns.append(converted_object)
                    log_debug(f"Added calculated column '{converted_object.name}' to table '{target_table.name}'")

                self.converted_calculations.append({
                    "internal_name": entry["internal_name"],
                    "bo_name": obj.name,
                    "formula_bo": obj.expression,
                    "name": converted_object.name,
                    "expression": dax_expression,
                    "table_name": target_table.name,
                    "formula_type": role,
                    "used_ai": used_ai,
                    "depends_on_measures": dependency_info.get("depends_on_measures", False),
                    "measure_deps": dependency_info.get("measure_deps", []),
                    "_object_ref": converted_object,
                })

            except Exception as e:
                log_warning(f"Failed to convert object {obj.name}: {e}")
                logging_helper(
                    f"Calculation {conversion_index}/{total_calculations} - '{obj.name}' conversion failed: {str(e)}",
                    message_type="warning",
                    phase="conversion",
                    step_name="calculation_conversion_failed",
                    options={
                        "calculation_name": obj.name,
                        "calculation_index": conversion_index,
                        "total_calculations": total_calculations,
                        "formula_type": role,
                        "error": str(e),
                    },
                )

        # Deduplicate measures against columns for each table
        rename_events.extend(self._deduplicate_table_measures(tables))
        if rename_events:
            self._rewrite_calculation_references(tables, rename_events)

        repoint_events = self._deduplicate_model_measures_across_tables(tables)
        if repoint_events:
            self._rewrite_calculation_references(tables, repoint_events)

        self._refresh_converted_calculation_records(tables)

    def _build_calculation_entries(
        self,
        universe: BoUniverse,
        tables: list[PbiTable],
        table_name_map: dict,
    ) -> list[dict]:
        """Prepare calculation metadata before conversion."""
        entries: list[dict] = []
        parsed_calculations = self.calculated_field_parser.extract_calculations(universe, tables)
        self.calculation_converter.reference_resolver = self.calculated_field_parser.reference_resolver

        for index, parsed in enumerate(parsed_calculations, start=1):
            target_table = table_name_map.get(parsed.table_name.lower())
            if not target_table:
                continue
            entries.append({
                "internal_name": f"calc_{index}",
                "object": parsed.obj,
                "role": parsed.calculation_type.value,
                "target_table": target_table,
                "powerbi_name": self.table_generator._sanitize_name(parsed.obj.name),
            })

        dependency_resolver = DependencyResolver([
            {
                "InternalName": entry["internal_name"],
                "BOName": entry["object"].name,
                "PowerBIName": entry["powerbi_name"],
                "FormulaBO": entry["object"].expression,
                "FormulaTypeBO": entry["role"],
                "TableName": entry["target_table"].name,
                "DataType": entry["object"].data_type,
            }
            for entry in entries
        ])
        self.calculation_converter.dependency_resolver = dependency_resolver

        order_index = {
            internal_name: index
            for index, internal_name in enumerate(dependency_resolver.get_conversion_order())
        }
        entries.sort(key=lambda entry: order_index.get(entry["internal_name"], len(order_index)))

        return entries

    def _unique_column_name(self, table: PbiTable, name: str) -> str:
        """Avoid invalid column name collisions inside a table."""
        taken_names = {column.name.casefold() for column in table.columns}
        taken_names.update(measure.name.casefold() for measure in table.measures)
        candidate = name
        suffix = 2

        while candidate.casefold() in taken_names:
            candidate = f"{name} Calc {suffix}"
            suffix += 1

        if candidate != name:
            log_info(f"Table '{table.name}': Renamed calculated column '{name}' to '{candidate}'")

        return candidate

    def _deduplicate_table_measures(self, tables: list[PbiTable]) -> list[dict]:
        """
        Deduplicate measures against columns for each table.

        Handles cases where a measure has the same name as an existing column
        by either skipping simple aggregations or renaming the measure.
        """
        rename_events: list[dict] = []
        for table in tables:
            if not table.measures:
                continue

            # Run deduplication
            deduplicated_measures, results = deduplicate_measures_for_table(
                columns=table.columns,
                measures=table.measures,
                column_name_attr='name',
                measure_name_attr='name',
                measure_expression_attr='expression',
                skip_simple_aggregations=True,
            )

            # Log results
            for result in results:
                if result.was_skipped:
                    log_debug(
                        f"Table '{table.name}': Skipped measure '{result.original_name}' "
                        f"({result.skip_reason})"
                    )
                elif result.was_renamed:
                    log_info(
                        f"Table '{table.name}': Renamed measure '{result.original_name}' "
                        f"to '{result.final_name}'"
                    )
                    rename_events.append({
                        "kind": "measure_rename",
                        "table_name": table.name,
                        "old_name": result.original_name,
                        "new_name": result.final_name,
                    })

            # Update table measures
            table.measures = deduplicated_measures

        return rename_events

    def _deduplicate_model_measures_across_tables(self, tables: list[PbiTable]) -> list[dict]:
        """Mirror Tableau's cross-table measure deduplication policy."""
        measures_by_name: dict[str, list[tuple[PbiTable, object]]] = {}
        for table in tables:
            for measure in table.measures:
                measures_by_name.setdefault(measure.name.lower(), []).append((table, measure))

        repoint_events: list[dict] = []
        for measure_name, instances in measures_by_name.items():
            if len(instances) <= 1:
                continue

            scored = []
            for table, measure in instances:
                score = ord(table.name[0].lower()) if table.name else 0
                scored.append((score, table.name.lower(), table, measure))

            scored.sort(key=lambda item: (item[0], item[1]))
            _, _, keep_table, keep_measure = scored[0]

            for _, _, table, measure in scored[1:]:
                table.measures = [item for item in table.measures if item is not measure]
                repoint_events.append({
                    "kind": "measure_repoint",
                    "old_table_name": table.name,
                    "new_table_name": keep_table.name,
                    "old_name": measure.name,
                    "new_name": keep_measure.name,
                })

            removed_tables = [table.name for _, _, table, _ in scored[1:]]
            log_info(
                f"Deduplicated cross-table measure '{measure_name}' kept in "
                f"'{keep_table.name}', removed from {removed_tables}"
            )

        return repoint_events

    def _rewrite_calculation_references(self, tables: list[PbiTable], events: list[dict]) -> None:
        """Rewrite DAX references after calculation names are renamed or repointed."""
        if not events:
            return

        for table in tables:
            for measure in table.measures:
                measure.expression = self._apply_reference_events(measure.expression, events)
            for column in table.columns:
                if not getattr(column, "is_calculated", False):
                    continue
                expression = getattr(column, "expression", None) or column.source_column or ""
                updated = self._apply_reference_events(expression, events)
                column.expression = updated
                column.source_column = updated

    def _apply_reference_events(self, expression: str, events: list[dict]) -> str:
        """Apply rename and repoint events to a DAX expression."""
        updated = expression or ""
        for event in events:
            old_name = re.escape(event["old_name"])
            new_name = event["new_name"]
            if event["kind"] == "measure_repoint":
                old_table = re.escape(event["old_table_name"])
                updated = re.sub(
                    rf"(?:'|){old_table}(?:'|)\s*\[\s*{old_name}\s*\]",
                    f"[{new_name}]",
                    updated,
                )
                continue

            table_name = re.escape(event["table_name"])
            updated = re.sub(
                rf"(?:'|){table_name}(?:'|)\s*\[\s*{old_name}\s*\]",
                f"'{event['table_name']}'[{new_name}]",
                updated,
            )
            updated = re.sub(
                rf"(?<![\w'])\[\s*{old_name}\s*\]",
                f"[{new_name}]",
                updated,
            )

        return updated

    def _refresh_converted_calculation_records(self, tables: list[PbiTable]) -> None:
        """Sync converted calculation records with the final model state."""
        active_objects: dict[int, tuple[str, object]] = {}
        for table in tables:
            for measure in table.measures:
                active_objects[id(measure)] = (table.name, measure)
            for column in table.columns:
                if getattr(column, "is_calculated", False):
                    active_objects[id(column)] = (table.name, column)

        refreshed: list[dict] = []
        for record in self.converted_calculations:
            obj = record.get("_object_ref")
            if obj is None:
                refreshed.append(record)
                continue

            active = active_objects.get(id(obj))
            if not active:
                continue

            table_name, active_object = active
            refreshed.append({
                "internal_name": record.get("internal_name"),
                "bo_name": record.get("bo_name"),
                "formula_bo": record.get("formula_bo"),
                "name": active_object.name,
                "expression": getattr(active_object, "expression", None) or getattr(active_object, "source_column", "") or "",
                "table_name": table_name,
                "formula_type": record.get("formula_type"),
                "used_ai": record.get("used_ai", False),
                "depends_on_measures": record.get("depends_on_measures", False),
                "measure_deps": record.get("measure_deps", []),
            })

        self.converted_calculations = refreshed

    def _generate_relationships(
        self,
        universe: BoUniverse,
    ) -> list[PbiRelationship]:
        """
        Generate Power BI relationships from universe joins.
        """
        if not universe.joins:
            return []

        log_debug(f"Converting {len(universe.joins)} joins to relationships")

        relationships = self.join_converter.convert_all(universe.joins)

        # Log any ambiguous paths
        active_count = sum(1 for r in relationships if r.is_active)
        if active_count < len(relationships):
            log_warning(
                f"Deactivated {len(relationships) - active_count} relationships "
                "due to ambiguous paths"
            )
            self.warnings.append(
                MigrationWarning(
                    code="RELATIONSHIPS_DEACTIVATED",
                    message=f"{len(relationships) - active_count} relationships deactivated",
                    source_object="relationships",
                    details="Review relationship paths and activate as needed",
                )
            )

        return relationships

    def get_warnings(self) -> list[MigrationWarning]:
        """Get warnings from the last generation."""
        return self.warnings

    def get_converted_calculations(self) -> list[dict]:
        """Return calculation conversion records for calculations.json."""
        return [
            {
                key: value
                for key, value in calculation.items()
                if not key.startswith("_")
            }
            for calculation in self.converted_calculations
        ]

    def generate_preview(
        self,
        universe: BoUniverse,
        max_tables: int = 5,
    ) -> dict:
        """
        Generate a preview of the conversion.

        Useful for showing users what will be converted before
        committing to full generation.

        Args:
            universe: Parsed SAP BO universe
            max_tables: Maximum tables to include in preview

        Returns:
            Preview dictionary with summary and samples
        """
        tables = universe.tables[:max_tables]
        objects = universe.objects[:10]
        joins = universe.joins[:5]

        # Convert sample items
        sample_tables = []
        for table in tables:
            try:
                pbi_table = self.table_generator.generate_from_bo_table(
                    table,
                    universe.connection,
                )
                sample_tables.append({
                    'source_name': table.name,
                    'target_name': pbi_table.name,
                    'column_count': len(pbi_table.columns),
                    'measure_count': len(pbi_table.measures),
                })
            except Exception as e:
                sample_tables.append({
                    'source_name': table.name,
                    'error': str(e),
                })

        sample_relationships = []
        for join in joins:
            try:
                rel = self.join_converter.convert(join)
                sample_relationships.append({
                    'source': join.name,
                    'from_table': rel.from_table,
                    'to_table': rel.to_table,
                    'cardinality': rel.cardinality.value,
                })
            except Exception as e:
                sample_relationships.append({
                    'source': join.name,
                    'error': str(e),
                })

        return {
            'summary': {
                'universe_name': universe.name,
                'total_tables': len(universe.tables),
                'total_objects': len(universe.objects),
                'total_joins': len(universe.joins),
            },
            'sample_tables': sample_tables,
            'sample_relationships': sample_relationships,
            'truncated': {
                'tables': len(universe.tables) > max_tables,
                'objects': len(universe.objects) > 10,
                'joins': len(universe.joins) > 5,
            }
        }
