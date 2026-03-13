"""
Data Type Mapper for SAP BO to Power BI conversion.

Maps SAP BO data types to Power BI data types.
"""

from ..models import DataType


class DatatypeMapper:
    """Maps SAP BO data types to Power BI data types."""

    # SAP BO to Power BI type mapping
    TYPE_MAP: dict[str, DataType] = {
        # String types
        'character': DataType.STRING,
        'char': DataType.STRING,
        'varchar': DataType.STRING,
        'varchar2': DataType.STRING,
        'nvarchar': DataType.STRING,
        'nvarchar2': DataType.STRING,
        'text': DataType.STRING,
        'ntext': DataType.STRING,
        'long text': DataType.STRING,
        'longtext': DataType.STRING,
        'string': DataType.STRING,
        'clob': DataType.STRING,
        'nclob': DataType.STRING,

        # Numeric types
        'numeric': DataType.DOUBLE,
        'number': DataType.DOUBLE,
        'decimal': DataType.DECIMAL,
        'real': DataType.DOUBLE,
        'float': DataType.DOUBLE,
        'double': DataType.DOUBLE,
        'double precision': DataType.DOUBLE,
        'money': DataType.DECIMAL,
        'smallmoney': DataType.DECIMAL,
        'currency': DataType.DECIMAL,

        # Integer types
        'integer': DataType.INT64,
        'int': DataType.INT64,
        'bigint': DataType.INT64,
        'smallint': DataType.INT64,
        'tinyint': DataType.INT64,
        'mediumint': DataType.INT64,
        'long': DataType.INT64,

        # Date/Time types
        'date': DataType.DATE,
        'datetime': DataType.DATETIME,
        'datetime2': DataType.DATETIME,
        'timestamp': DataType.DATETIME,
        'smalldatetime': DataType.DATETIME,
        'time': DataType.TIME,

        # Boolean types
        'boolean': DataType.BOOLEAN,
        'bool': DataType.BOOLEAN,
        'bit': DataType.BOOLEAN,
        'logical': DataType.BOOLEAN,

        # Binary types
        'blob': DataType.BINARY,
        'binary': DataType.BINARY,
        'varbinary': DataType.BINARY,
        'image': DataType.BINARY,
        'raw': DataType.BINARY,
        'long raw': DataType.BINARY,
    }

    # TMDL type names
    TMDL_TYPE_MAP: dict[DataType, str] = {
        DataType.STRING: 'string',
        DataType.INT64: 'int64',
        DataType.DOUBLE: 'double',
        DataType.DECIMAL: 'decimal',
        DataType.BOOLEAN: 'boolean',
        DataType.DATETIME: 'dateTime',
        DataType.DATE: 'dateTime',
        DataType.TIME: 'dateTime',
        DataType.BINARY: 'binary',
    }

    @classmethod
    def map_type(cls, bo_type: str) -> DataType:
        """
        Map a SAP BO data type to Power BI data type.

        Args:
            bo_type: SAP BO data type string

        Returns:
            Power BI DataType enum value
        """
        if not bo_type:
            return DataType.STRING

        # Normalize the type string
        type_lower = bo_type.lower().strip()

        # Direct lookup
        if type_lower in cls.TYPE_MAP:
            return cls.TYPE_MAP[type_lower]

        # Try partial matching
        for key, value in cls.TYPE_MAP.items():
            if key in type_lower or type_lower in key:
                return value

        # Default to string
        return DataType.STRING

    @classmethod
    def get_tmdl_type(cls, data_type: DataType) -> str:
        """
        Get the TMDL type string for a DataType.

        Args:
            data_type: Power BI DataType enum value

        Returns:
            TMDL type string
        """
        return cls.TMDL_TYPE_MAP.get(data_type, 'string')

    @classmethod
    def map_to_tmdl(cls, bo_type: str) -> str:
        """
        Map SAP BO type directly to TMDL type string.

        Args:
            bo_type: SAP BO data type string

        Returns:
            TMDL type string
        """
        data_type = cls.map_type(bo_type)
        return cls.get_tmdl_type(data_type)

    @classmethod
    def get_summarize_by(cls, data_type: DataType) -> str:
        """
        Get the default summarizeBy value for a data type.

        Args:
            data_type: Power BI DataType

        Returns:
            summarizeBy value string
        """
        if data_type in (DataType.INT64, DataType.DOUBLE, DataType.DECIMAL):
            return 'sum'
        return 'none'

    @classmethod
    def get_format_string(cls, data_type: DataType, bo_format: str = None) -> str:
        """
        Get a format string for a data type.

        Args:
            data_type: Power BI DataType
            bo_format: Optional SAP BO format string

        Returns:
            Power BI format string
        """
        # If BO format provided, try to convert it
        if bo_format:
            return cls._convert_format_string(bo_format)

        # Default formats
        defaults = {
            DataType.INT64: '0',
            DataType.DOUBLE: '#,##0.00',
            DataType.DECIMAL: '#,##0.00',
            DataType.DATE: 'Short Date',
            DataType.DATETIME: 'General Date',
            DataType.TIME: 'Long Time',
            DataType.BOOLEAN: 'TRUE/FALSE',
        }

        return defaults.get(data_type, '')

    @classmethod
    def _convert_format_string(cls, bo_format: str) -> str:
        """
        Convert SAP BO format string to Power BI format.

        Args:
            bo_format: SAP BO format string

        Returns:
            Power BI format string
        """
        # Basic conversion - SAP BO and Power BI use similar format strings
        # but there are some differences

        # Common patterns to convert
        conversions = {
            'N0': '0',
            'N1': '#,##0.0',
            'N2': '#,##0.00',
            'N3': '#,##0.000',
            'P0': '0%',
            'P1': '0.0%',
            'P2': '0.00%',
            'C0': '$#,##0',
            'C2': '$#,##0.00',
            'D': 'Short Date',
            'T': 'Long Time',
            'G': 'General Date',
        }

        upper_format = bo_format.upper()
        if upper_format in conversions:
            return conversions[upper_format]

        # Return as-is if no conversion needed
        return bo_format
