# SAP BO Migrator Commands

## Run Migration Tests

```bash
# Single UNV file migration
python tests/test_sap_bo_migration.py --input "input/POC/GWMG Analytics - CG.unv"

# Single UNV file with online PBIT compilation
python tests/test_sap_bo_migration.py --input "input/POC/GWMG Analytics - CG.unv" --with-online-compile

# Verbose output
python tests/test_sap_bo_migration.py --input "input/POC/GWMG Analytics - CG.unv" --with-online-compile --verbose

# Custom output directory
python tests/test_sap_bo_migration.py --input "input/POC/GWMG Analytics - CG.unv" --output test_output/my_run

# Run all files in input/
python tests/test_sap_bo_migration.py --verbose

# Run all with online compile
python tests/test_sap_bo_migration.py --with-online-compile --verbose

# Custom compile endpoint
python tests/test_sap_bo_migration.py --input "input/POC/GWMG Analytics - CG.unv" --with-online-compile --online-endpoint "https://custom-endpoint.example.com"
```

## Run Parser Unit Tests

```bash
python -m pytest tests/test_unv_binary_parser.py -v
```

## Run All Tests

```bash
python -m pytest tests/ -v
```
