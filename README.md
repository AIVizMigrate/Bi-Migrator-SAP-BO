# SAP BusinessObjects to Power BI Migrator

A Python tool for migrating SAP BusinessObjects Universe files (.unx, .unv),
Crystal Reports (`.rpt + .rdl`), and IDT project assets to Power BI artifacts.

## Features

- **Parse SAP BO Universe Files**: Support for both modern (.unx) and legacy (.unv) formats
- **Crystal Reports Migration Path**: Combined `.rpt + .rdl` support using Crystal metadata plus paginated datasets/queries
- **Convert Expressions to DAX**: Automatic conversion of SAP BO expressions to DAX
- **Generate Power BI TMDL**: Output ready for Power BI Desktop import
- **Relationship Mapping**: Convert SAP BO joins to Power BI relationships
- **Data Type Mapping**: Comprehensive type conversion between platforms
- **Progress Tracking**: Real-time progress updates via callbacks

## Installation

```bash
pip install -r requirements.txt
```

For development:
```bash
pip install -r requirements-dev.txt
```

## Quick Start

### Python API

```python
from sap_bo_migrator import migrate_single_universe, migrate_crystal_report

result = migrate_single_universe(
    input_path="path/to/universe.unx",
    output_dir="path/to/output",
    model_name="MyPowerBIModel"
)

crystal_result = migrate_crystal_report(
    rpt_path="path/to/report.rpt",
    rdl_path="path/to/report.rdl",
    output_dir="path/to/output",
    model_name="MyCrystalReport"
)

if result.success:
    print(f"Migration complete!")
    print(f"Tables: {result.tables_count}")
    print(f"Measures: {result.measures_count}")
else:
    for error in result.errors:
        print(f"Error: {error.message}")
```

### Command Line

```bash
python -m sap_bo_migrator.main universe.unx -o ./output -n "MyModel" -v
```

## Architecture

```
sap_bo_migrator/
├── models.py           # Data models (BO and PBI)
├── main.py             # Entry point and orchestration
├── parsers/            # Input file parsers
│   ├── base_parser.py  # Abstract base parser
│   ├── unx_parser.py   # UNX file parser
│   └── unv_parser.py   # UNV file parser
├── converters/         # Conversion logic
│   ├── expression_converter.py
│   ├── function_mapper.py
│   ├── datatype_mapper.py
│   └── join_converter.py
├── generators/         # Output generators
│   ├── tmdl_generator.py
│   ├── model_generator.py
│   └── table_generator.py
├── templates/          # Jinja2 TMDL templates
├── config/             # Configuration
└── common/             # Utilities
```

## Supported Conversions

### SAP BO Functions → DAX

| SAP BO | DAX |
|--------|-----|
| Sum() | SUM() |
| Count() | COUNT() |
| Avg() | AVERAGE() |
| Min() | MIN() |
| Max() | MAX() |
| Year() | YEAR() |
| Month() | MONTH() |
| If() | IF() |
| IsNull() | ISBLANK() |
| Concatenate() | CONCATENATE() |
| ... | ... |

See `converters/function_mapper.py` for complete list.

### Data Types

| SAP BO | Power BI |
|--------|----------|
| Character/Varchar | String |
| Integer/Int | Int64 |
| Numeric/Float | Double |
| Decimal | Decimal |
| Date | DateTime |
| Boolean | Boolean |

## Configuration

Create a `config.yaml` file:

```yaml
parser:
  max_file_size_mb: 100
  strict_mode: false

converter:
  use_llm_fallback: false

generator:
  culture: en-US
  sanitize_names: true

output:
  log_level: INFO
```

## Integration with BI Migrator Platform

This package is designed to integrate with the BI Migrator platform:

```python
from sap_bo_migrator import SapBoMigrator
from sap_bo_migrator.common.logging_service import LoggingService

# Create migrator with WebSocket progress callback
def ws_callback(phase, percent, message):
    websocket.send(json.dumps({
        "type": "progress",
        "phase": phase,
        "percent": percent,
        "message": message
    }))

migrator = SapBoMigrator(
    progress_callback=ws_callback
)

result = migrator.migrate(
    input_path=uploaded_file,
    output_dir=job_output_dir
)
```

## License

Proprietary - BI Migrator Platform
