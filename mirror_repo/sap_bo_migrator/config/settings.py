"""
Settings module for SAP BO Migrator.

Provides configuration management through environment variables,
YAML files, and runtime settings.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
import yaml


@dataclass
class ParserSettings:
    """Parser configuration settings."""
    # File handling
    max_file_size_mb: int = 100
    default_encoding: str = "utf-8"
    fallback_encodings: list[str] = field(
        default_factory=lambda: ["utf-8", "utf-16", "iso-8859-1", "cp1252"]
    )

    # Parsing behavior
    strict_mode: bool = False
    skip_invalid_objects: bool = True
    preserve_original_names: bool = False


@dataclass
class ConverterSettings:
    """Converter configuration settings."""
    # Expression conversion
    use_llm_fallback: bool = False
    llm_confidence_threshold: float = 0.7

    # Type mapping
    default_string_type: str = "string"
    default_numeric_type: str = "double"

    # DAX generation
    wrap_in_calculate: bool = True
    use_strict_dax: bool = True

    # DAX API settings (AI-powered conversion)
    use_dax_api: bool = True  # SAP BO should attempt AI conversion by default
    dax_api_url: str = "http://localhost:8082/sap-bo"  # DAX API endpoint
    dax_api_timeout: int = 30  # API timeout in seconds
    use_rag: bool = True  # Use RAG for enhanced conversion


@dataclass
class GeneratorSettings:
    """Generator configuration settings."""
    # Output format
    tmdl_version: str = "1567"
    culture: str = "en-US"

    # Naming
    sanitize_names: bool = True
    max_name_length: int = 100
    measures_table_suffix: str = "_Measures"

    # M-Query generation
    generate_partitions: bool = True
    default_import_mode: str = "import"


@dataclass
class OutputSettings:
    """Output configuration settings."""
    # Directory structure
    create_subdirectories: bool = True
    output_encoding: str = "utf-8"

    # Logging
    log_level: str = "INFO"
    log_to_file: bool = False
    log_file_path: Optional[str] = None


@dataclass
class Settings:
    """Main settings container for SAP BO Migrator."""
    parser: ParserSettings = field(default_factory=ParserSettings)
    converter: ConverterSettings = field(default_factory=ConverterSettings)
    generator: GeneratorSettings = field(default_factory=GeneratorSettings)
    output: OutputSettings = field(default_factory=OutputSettings)

    # Runtime settings
    job_id: Optional[str] = None
    dry_run: bool = False
    verbose: bool = False

    @classmethod
    def from_dict(cls, data: dict) -> "Settings":
        """Create Settings from a dictionary."""
        settings = cls()

        if "parser" in data:
            for key, value in data["parser"].items():
                if hasattr(settings.parser, key):
                    setattr(settings.parser, key, value)

        if "converter" in data:
            for key, value in data["converter"].items():
                if hasattr(settings.converter, key):
                    setattr(settings.converter, key, value)

        if "generator" in data:
            for key, value in data["generator"].items():
                if hasattr(settings.generator, key):
                    setattr(settings.generator, key, value)

        if "output" in data:
            for key, value in data["output"].items():
                if hasattr(settings.output, key):
                    setattr(settings.output, key, value)

        # Top-level settings
        if "job_id" in data:
            settings.job_id = data["job_id"]
        if "dry_run" in data:
            settings.dry_run = data["dry_run"]
        if "verbose" in data:
            settings.verbose = data["verbose"]

        return settings

    @classmethod
    def from_yaml(cls, yaml_path: str) -> "Settings":
        """Load settings from a YAML file."""
        path = Path(yaml_path)
        if not path.exists():
            raise FileNotFoundError(f"Settings file not found: {yaml_path}")

        with open(path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}

        return cls.from_dict(data)

    @classmethod
    def from_env(cls) -> "Settings":
        """Load settings from environment variables."""
        settings = cls()

        # Parser settings
        if max_size := os.getenv("SAP_BO_MAX_FILE_SIZE_MB"):
            settings.parser.max_file_size_mb = int(max_size)
        if encoding := os.getenv("SAP_BO_DEFAULT_ENCODING"):
            settings.parser.default_encoding = encoding

        # Converter settings
        if use_llm := os.getenv("SAP_BO_USE_LLM"):
            settings.converter.use_llm_fallback = use_llm.lower() == "true"
        if use_dax_api := os.getenv("SAP_BO_USE_DAX_API", os.getenv("DAX_API_ENABLED")):
            settings.converter.use_dax_api = use_dax_api.lower() == "true"
        if dax_api_url := os.getenv("SAP_BO_DAX_API_URL", os.getenv("DAX_API_URL")):
            settings.converter.dax_api_url = dax_api_url
        if dax_api_timeout := os.getenv("SAP_BO_DAX_API_TIMEOUT", os.getenv("DAX_API_TIMEOUT")):
            settings.converter.dax_api_timeout = int(dax_api_timeout)
        if use_rag := os.getenv("SAP_BO_USE_RAG", os.getenv("DAX_API_USE_RAG")):
            settings.converter.use_rag = use_rag.lower() == "true"

        # Generator settings
        if culture := os.getenv("SAP_BO_CULTURE"):
            settings.generator.culture = culture

        # Output settings
        if log_level := os.getenv("SAP_BO_LOG_LEVEL"):
            settings.output.log_level = log_level

        return settings

    def to_dict(self) -> dict:
        """Convert settings to dictionary."""
        return {
            "parser": {
                "max_file_size_mb": self.parser.max_file_size_mb,
                "default_encoding": self.parser.default_encoding,
                "fallback_encodings": self.parser.fallback_encodings,
                "strict_mode": self.parser.strict_mode,
                "skip_invalid_objects": self.parser.skip_invalid_objects,
                "preserve_original_names": self.parser.preserve_original_names,
            },
            "converter": {
                "use_llm_fallback": self.converter.use_llm_fallback,
                "llm_confidence_threshold": self.converter.llm_confidence_threshold,
                "default_string_type": self.converter.default_string_type,
                "default_numeric_type": self.converter.default_numeric_type,
                "wrap_in_calculate": self.converter.wrap_in_calculate,
                "use_strict_dax": self.converter.use_strict_dax,
                "use_dax_api": self.converter.use_dax_api,
                "dax_api_url": self.converter.dax_api_url,
                "dax_api_timeout": self.converter.dax_api_timeout,
                "use_rag": self.converter.use_rag,
            },
            "generator": {
                "tmdl_version": self.generator.tmdl_version,
                "culture": self.generator.culture,
                "sanitize_names": self.generator.sanitize_names,
                "max_name_length": self.generator.max_name_length,
                "measures_table_suffix": self.generator.measures_table_suffix,
                "generate_partitions": self.generator.generate_partitions,
                "default_import_mode": self.generator.default_import_mode,
            },
            "output": {
                "create_subdirectories": self.output.create_subdirectories,
                "output_encoding": self.output.output_encoding,
                "log_level": self.output.log_level,
                "log_to_file": self.output.log_to_file,
                "log_file_path": self.output.log_file_path,
            },
            "job_id": self.job_id,
            "dry_run": self.dry_run,
            "verbose": self.verbose,
        }


def load_settings(
    yaml_path: Optional[str] = None,
    use_env: bool = True,
    overrides: Optional[dict] = None,
) -> Settings:
    """
    Load settings from multiple sources with priority.

    Priority (highest to lowest):
    1. Runtime overrides
    2. YAML file
    3. Environment variables
    4. Defaults

    Args:
        yaml_path: Optional path to YAML settings file
        use_env: Whether to load from environment variables
        overrides: Runtime override dictionary

    Returns:
        Merged Settings object
    """
    # Start with defaults
    settings = Settings()

    # Apply environment variables
    if use_env:
        env_settings = Settings.from_env()
        settings = _merge_settings(settings, env_settings)

    # Apply YAML file
    if yaml_path and Path(yaml_path).exists():
        yaml_settings = Settings.from_yaml(yaml_path)
        settings = _merge_settings(settings, yaml_settings)

    # Apply runtime overrides
    if overrides:
        override_settings = Settings.from_dict(overrides)
        settings = _merge_settings(settings, override_settings)

    return settings


def _merge_settings(base: Settings, override: Settings) -> Settings:
    """Merge two settings objects, with override taking precedence."""
    merged = Settings()

    def merge_section(base_section, override_section, default_section) -> None:
        for field_name in default_section.__dataclass_fields__:
            base_val = getattr(base_section, field_name)
            override_val = getattr(override_section, field_name)
            default_val = getattr(default_section, field_name)
            setattr(
                merged_section_map[id(base_section)],
                field_name,
                override_val if override_val != default_val else base_val,
            )

    merged_section_map = {
        id(base.parser): merged.parser,
        id(base.converter): merged.converter,
        id(base.generator): merged.generator,
        id(base.output): merged.output,
    }

    merge_section(base.parser, override.parser, ParserSettings())
    merge_section(base.converter, override.converter, ConverterSettings())
    merge_section(base.generator, override.generator, GeneratorSettings())
    merge_section(base.output, override.output, OutputSettings())

    for field_name in ["job_id", "dry_run", "verbose"]:
        base_val = getattr(base, field_name)
        override_val = getattr(override, field_name)
        default_val = getattr(Settings(), field_name)
        setattr(merged, field_name, override_val if override_val != default_val else base_val)

    return merged
