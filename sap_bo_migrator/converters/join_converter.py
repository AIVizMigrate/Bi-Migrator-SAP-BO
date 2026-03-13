"""
Join Converter for SAP BO to Power BI conversion.

Converts SAP BO joins to Power BI relationships.
"""

from typing import Optional

from ..models import (
    BoJoin,
    PbiRelationship,
    Cardinality,
    CrossFilterDirection,
)


class JoinConverter:
    """Converts SAP BO joins to Power BI relationships."""

    # Cardinality mapping
    CARDINALITY_MAP: dict[str, Cardinality] = {
        '1:1': Cardinality.ONE_TO_ONE,
        '1:N': Cardinality.ONE_TO_MANY,
        'N:1': Cardinality.MANY_TO_ONE,
        'N:N': Cardinality.MANY_TO_MANY,
        '1-1': Cardinality.ONE_TO_ONE,
        '1-N': Cardinality.ONE_TO_MANY,
        'N-1': Cardinality.MANY_TO_ONE,
        'N-N': Cardinality.MANY_TO_MANY,
        'ONE_TO_ONE': Cardinality.ONE_TO_ONE,
        'ONE_TO_MANY': Cardinality.ONE_TO_MANY,
        'MANY_TO_ONE': Cardinality.MANY_TO_ONE,
        'MANY_TO_MANY': Cardinality.MANY_TO_MANY,
    }

    def convert(self, join: BoJoin) -> PbiRelationship:
        """
        Convert a SAP BO join to a Power BI relationship.

        Args:
            join: SAP BO join definition

        Returns:
            Power BI relationship definition
        """
        # Map cardinality
        cardinality = self._map_cardinality(join.cardinality)

        # Determine cross-filter direction based on outer join
        cross_filter = self._determine_cross_filter(
            join.outer_join_type,
            cardinality,
        )

        # For many-to-one, the "from" is the many side (fact table)
        # and "to" is the one side (dimension table)
        from_table = join.left_table
        from_column = join.left_column
        to_table = join.right_table
        to_column = join.right_column

        # Swap if cardinality indicates opposite direction
        if cardinality == Cardinality.ONE_TO_MANY:
            # In Power BI, we typically want many-to-one
            # So swap to make left the "many" side
            from_table, to_table = to_table, from_table
            from_column, to_column = to_column, from_column
            cardinality = Cardinality.MANY_TO_ONE

        return PbiRelationship(
            name=join.name,
            from_table=from_table,
            from_column=from_column,
            to_table=to_table,
            to_column=to_column,
            cardinality=cardinality,
            cross_filter_direction=cross_filter,
            is_active=True,
        )

    def convert_all(self, joins: list[BoJoin]) -> list[PbiRelationship]:
        """
        Convert multiple joins to relationships.

        Handles ambiguous path detection and deactivation.

        Args:
            joins: List of SAP BO joins

        Returns:
            List of Power BI relationships
        """
        relationships = []
        table_connections: dict[tuple[str, str], list[PbiRelationship]] = {}

        for join in joins:
            rel = self.convert(join)
            relationships.append(rel)

            # Track connections for ambiguity detection
            key = tuple(sorted([rel.from_table, rel.to_table]))
            if key not in table_connections:
                table_connections[key] = []
            table_connections[key].append(rel)

        # Detect and handle ambiguous paths
        self._handle_ambiguous_paths(relationships, table_connections)

        return relationships

    def _map_cardinality(self, bo_cardinality: str) -> Cardinality:
        """Map SAP BO cardinality to Power BI cardinality."""
        upper = bo_cardinality.upper() if bo_cardinality else 'N:1'
        return self.CARDINALITY_MAP.get(upper, Cardinality.MANY_TO_ONE)

    def _determine_cross_filter(
        self,
        outer_join_type: Optional[str],
        cardinality: Cardinality,
    ) -> CrossFilterDirection:
        """
        Determine cross-filter direction based on join type.

        Args:
            outer_join_type: Type of outer join (left, right, full, None)
            cardinality: Relationship cardinality

        Returns:
            Cross-filter direction
        """
        # For outer joins, we often need bidirectional filtering
        if outer_join_type:
            outer_lower = outer_join_type.lower()
            if outer_lower in ('left', 'right', 'full'):
                return CrossFilterDirection.BOTH

        # For many-to-many, Power BI requires specific handling
        if cardinality == Cardinality.MANY_TO_MANY:
            return CrossFilterDirection.BOTH

        # Default to single direction
        return CrossFilterDirection.SINGLE

    def _handle_ambiguous_paths(
        self,
        relationships: list[PbiRelationship],
        table_connections: dict[tuple[str, str], list[PbiRelationship]],
    ) -> None:
        """
        Handle ambiguous relationship paths.

        When multiple relationships exist between the same tables,
        only one can be active.

        Args:
            relationships: List of relationships to process
            table_connections: Dictionary of table pairs to their relationships
        """
        for key, rels in table_connections.items():
            if len(rels) > 1:
                # Keep only the first relationship active
                for i, rel in enumerate(rels):
                    if i > 0:
                        rel.is_active = False

    def detect_star_schema(
        self,
        relationships: list[PbiRelationship],
    ) -> Optional[str]:
        """
        Detect if relationships form a star schema and identify the fact table.

        Args:
            relationships: List of relationships

        Returns:
            Name of the fact table if star schema detected, None otherwise
        """
        # Count connections per table
        connection_counts: dict[str, int] = {}

        for rel in relationships:
            from_table = rel.from_table
            to_table = rel.to_table

            connection_counts[from_table] = connection_counts.get(from_table, 0) + 1
            connection_counts[to_table] = connection_counts.get(to_table, 0) + 1

        if not connection_counts:
            return None

        # The fact table typically has the most connections (to dimension tables)
        # In many-to-one relationships, it's on the "from" (many) side
        fact_candidates = []
        for rel in relationships:
            if rel.cardinality == Cardinality.MANY_TO_ONE:
                fact_candidates.append(rel.from_table)

        if fact_candidates:
            # Return the most common candidate
            from collections import Counter
            counts = Counter(fact_candidates)
            return counts.most_common(1)[0][0]

        return None
