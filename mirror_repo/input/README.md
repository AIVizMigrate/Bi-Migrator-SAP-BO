# SAP BO Universe Input Files

Place your SAP BusinessObjects Universe files here for migration testing.

## Supported File Types

- `.unx` - Information Design Tool universes (SAP BO 4.x)
- `.unv` - Universe Design Tool universes (legacy format)

## Directory Structure

```
input/
├── sample_sales.unx          # Single universe file
├── sample_hr.unv             # Legacy format universe
├── project_a/                # Subdirectory for grouping
│   ├── finance.unx
│   └── operations.unx
└── README.md
```

## Sample Universe Requirements

For testing, universe files should contain:
- Data foundation with tables and joins
- Business layer with dimensions and measures
- Connection information (optional)

## Running Tests

```bash
# Test single file
python tests/test_sap_bo_migration.py --input ./input/sample.unx

# Test all files in directory
python tests/test_sap_bo_migration.py

# With PBIT compilation
python scripts/run_migration_and_compile.py --verbose
```

## Getting Sample Files

SAP BusinessObjects universe files can be exported from:
- SAP BusinessObjects Information Design Tool
- SAP BusinessObjects Universe Design Tool
- SAP BI Platform repository

Note: Ensure you have appropriate licenses and permissions for any universe files used.
