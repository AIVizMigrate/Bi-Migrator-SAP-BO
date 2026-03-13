"""
SAP BO Metadata Extractors.

Provides classes for extracting and saving intermediate metadata
during migration for debugging and traceability.
"""

from .metadata_extractor import MetadataExtractor, ProjectStructureGenerator

__all__ = [
    "MetadataExtractor",
    "ProjectStructureGenerator",
]
