"""
DAX API Client for SAP BO to Power BI conversion.

Provides a client for the BI-Migrator-DAX-API SAP BO conversion endpoints.
Enables AI-powered conversion of SAP BO expressions to DAX with RAG support.
"""

import logging
import requests
from urllib.parse import urlparse
from typing import Optional, Dict, List, Any
from dataclasses import dataclass

from ..common.log_utils import log_debug, log_warning, log_info

logger = logging.getLogger(__name__)


@dataclass
class DaxApiConfig:
    """Configuration for DAX API client."""
    base_url: str = "http://localhost:8082/sap-bo"
    timeout: int = 30
    use_rag: bool = True

    def __post_init__(self):
        """Normalize base URLs so root demo URLs resolve to the SAP BO endpoint."""
        base_url = (self.base_url or "").rstrip("/")
        if not base_url:
            self.base_url = "http://localhost:8082/sap-bo"
            return

        parsed = urlparse(base_url)
        path = parsed.path.rstrip("/")
        if not path:
            self.base_url = f"{base_url}/sap-bo"
        else:
            self.base_url = base_url


@dataclass
class DaxApiResponse:
    """Response from DAX API conversion."""
    success: bool
    dax_expression: Optional[str]
    original_expression: Optional[str]
    confidence: float = 0.0
    used_llm: bool = False
    used_rag: bool = False
    error: Optional[str] = None
    warnings: List[str] = None

    def __post_init__(self):
        if self.warnings is None:
            self.warnings = []


class DaxApiClient:
    """
    Client for the BI-Migrator-DAX-API SAP BO conversion service.

    Provides methods for converting SAP BO objects (measures, dimensions, expressions)
    to Power BI DAX using AI-powered conversion with RAG support.
    """

    def __init__(self, config: Optional[DaxApiConfig] = None):
        """
        Initialize the DAX API client.

        Args:
            config: API configuration
        """
        self.config = config or DaxApiConfig()
        self._session = requests.Session()
        self._is_available = None

    def check_availability(self) -> bool:
        """
        Check if the DAX API service is available.

        Returns:
            True if service is available
        """
        try:
            response = self._session.get(
                f"{self.config.base_url}/convert/rag/status",
                timeout=5
            )
            self._is_available = response.status_code == 200
            return self._is_available
        except Exception as e:
            log_warning(f"DAX API not available: {e}")
            self._is_available = False
            return False

    @property
    def is_available(self) -> bool:
        """Check if the API is available (cached)."""
        if self._is_available is None:
            self.check_availability()
        return self._is_available

    def convert_object(
        self,
        object_name: str,
        object_type: str,
        expression: str,
        table_name: str,
        aggregation: Optional[str] = None,
        data_type: Optional[str] = None,
        column_mappings: Optional[Dict[str, str]] = None,
        object_mappings: Optional[Dict[str, str]] = None,
    ) -> DaxApiResponse:
        """
        Convert a SAP BO business object to DAX via the API.

        Args:
            object_name: Name of the SAP BO object
            object_type: Type of object (dimension, measure, etc.)
            expression: SAP BO expression
            table_name: Target Power BI table name
            aggregation: Optional aggregation type
            data_type: Optional data type
            column_mappings: Optional column mappings
            object_mappings: Optional object mappings

        Returns:
            DaxApiResponse with conversion result
        """
        try:
            payload = {
                "object_name": object_name,
                "object_type": object_type,
                "expression": expression,
                "table_name": table_name,
                "aggregation": aggregation,
                "data_type": data_type,
                "column_mappings": column_mappings,
                "object_mappings": object_mappings,
                "use_rag": self.config.use_rag,
            }

            response = self._session.post(
                f"{self.config.base_url}/convert/object",
                json=payload,
                timeout=self.config.timeout,
            )

            if response.status_code == 200:
                data = response.json()
                return DaxApiResponse(
                    success=data.get("success", False),
                    dax_expression=data.get("dax_expression"),
                    original_expression=data.get("original_expression"),
                    confidence=data.get("confidence", 0.0),
                    used_llm=data.get("used_llm", False),
                    used_rag=data.get("used_rag", False),
                    error=data.get("error"),
                    warnings=data.get("warnings", []),
                )
            else:
                return DaxApiResponse(
                    success=False,
                    dax_expression=None,
                    original_expression=expression,
                    error=f"API error: {response.status_code}",
                )

        except requests.Timeout:
            return DaxApiResponse(
                success=False,
                dax_expression=None,
                original_expression=expression,
                error="API timeout",
            )
        except Exception as e:
            log_warning(f"DAX API call failed: {e}")
            return DaxApiResponse(
                success=False,
                dax_expression=None,
                original_expression=expression,
                error=str(e),
            )

    def convert_measure(
        self,
        measure_name: str,
        expression: str,
        table_name: str,
        aggregation: Optional[str] = None,
        column_mappings: Optional[Dict[str, str]] = None,
        object_mappings: Optional[Dict[str, str]] = None,
    ) -> DaxApiResponse:
        """
        Convert a SAP BO measure to DAX via the API.

        Args:
            measure_name: Name of the SAP BO measure
            expression: SAP BO expression
            table_name: Target Power BI table name
            aggregation: Optional aggregation type
            column_mappings: Optional column mappings
            object_mappings: Optional object mappings

        Returns:
            DaxApiResponse with conversion result
        """
        try:
            payload = {
                "measure_name": measure_name,
                "expression": expression,
                "table_name": table_name,
                "aggregation": aggregation,
                "column_mappings": column_mappings,
                "object_mappings": object_mappings,
                "use_rag": self.config.use_rag,
            }

            response = self._session.post(
                f"{self.config.base_url}/convert/measure",
                json=payload,
                timeout=self.config.timeout,
            )

            if response.status_code == 200:
                data = response.json()
                return DaxApiResponse(
                    success=data.get("success", False),
                    dax_expression=data.get("dax_expression"),
                    original_expression=data.get("original_expression"),
                    confidence=data.get("confidence", 0.0),
                    used_llm=data.get("used_llm", False),
                    used_rag=data.get("used_rag", False),
                    error=data.get("error"),
                    warnings=data.get("warnings", []),
                )
            else:
                return DaxApiResponse(
                    success=False,
                    dax_expression=None,
                    original_expression=expression,
                    error=f"API error: {response.status_code}",
                )

        except requests.Timeout:
            return DaxApiResponse(
                success=False,
                dax_expression=None,
                original_expression=expression,
                error="API timeout",
            )
        except Exception as e:
            log_warning(f"DAX API call failed: {e}")
            return DaxApiResponse(
                success=False,
                dax_expression=None,
                original_expression=expression,
                error=str(e),
            )

    def convert_dimension(
        self,
        dimension_name: str,
        expression: str,
        table_name: str,
        data_type: Optional[str] = None,
        column_mappings: Optional[Dict[str, str]] = None,
    ) -> DaxApiResponse:
        """
        Convert a SAP BO dimension to DAX calculated column via the API.

        Args:
            dimension_name: Name of the SAP BO dimension
            expression: SAP BO expression
            table_name: Target Power BI table name
            data_type: Optional data type
            column_mappings: Optional column mappings

        Returns:
            DaxApiResponse with conversion result
        """
        try:
            payload = {
                "dimension_name": dimension_name,
                "expression": expression,
                "table_name": table_name,
                "data_type": data_type or "string",
                "column_mappings": column_mappings,
                "use_rag": self.config.use_rag,
            }

            response = self._session.post(
                f"{self.config.base_url}/convert/dimension",
                json=payload,
                timeout=self.config.timeout,
            )

            if response.status_code == 200:
                data = response.json()
                return DaxApiResponse(
                    success=data.get("success", False),
                    dax_expression=data.get("dax_expression"),
                    original_expression=data.get("original_expression"),
                    confidence=data.get("confidence", 0.0),
                    used_llm=data.get("used_llm", False),
                    used_rag=data.get("used_rag", False),
                    error=data.get("error"),
                    warnings=data.get("warnings", []),
                )
            else:
                return DaxApiResponse(
                    success=False,
                    dax_expression=None,
                    original_expression=expression,
                    error=f"API error: {response.status_code}",
                )

        except requests.Timeout:
            return DaxApiResponse(
                success=False,
                dax_expression=None,
                original_expression=expression,
                error="API timeout",
            )
        except Exception as e:
            log_warning(f"DAX API call failed: {e}")
            return DaxApiResponse(
                success=False,
                dax_expression=None,
                original_expression=expression,
                error=str(e),
            )

    def convert_expression(
        self,
        expression: str,
        expression_type: str,
        table_name: str,
        column_mappings: Optional[Dict[str, str]] = None,
        object_mappings: Optional[Dict[str, str]] = None,
    ) -> DaxApiResponse:
        """
        Convert a generic SAP BO expression to DAX via the API.

        Args:
            expression: The SAP BO expression
            expression_type: Type (measure, dimension, filter)
            table_name: Target Power BI table name
            column_mappings: Optional column mappings
            object_mappings: Optional object mappings

        Returns:
            DaxApiResponse with conversion result
        """
        try:
            payload = {
                "expression": expression,
                "expression_type": expression_type,
                "table_name": table_name,
                "column_mappings": column_mappings,
                "object_mappings": object_mappings,
                "use_rag": self.config.use_rag,
            }

            response = self._session.post(
                f"{self.config.base_url}/convert/expression",
                json=payload,
                timeout=self.config.timeout,
            )

            if response.status_code == 200:
                data = response.json()
                return DaxApiResponse(
                    success=data.get("success", False),
                    dax_expression=data.get("dax_expression"),
                    original_expression=data.get("original_expression"),
                    confidence=data.get("confidence", 0.0),
                    used_llm=data.get("used_llm", False),
                    used_rag=data.get("used_rag", False),
                    error=data.get("error"),
                    warnings=data.get("warnings", []),
                )
            else:
                return DaxApiResponse(
                    success=False,
                    dax_expression=None,
                    original_expression=expression,
                    error=f"API error: {response.status_code}",
                )

        except requests.Timeout:
            return DaxApiResponse(
                success=False,
                dax_expression=None,
                original_expression=expression,
                error="API timeout",
            )
        except Exception as e:
            log_warning(f"DAX API call failed: {e}")
            return DaxApiResponse(
                success=False,
                dax_expression=None,
                original_expression=expression,
                error=str(e),
            )

    def convert_batch(
        self,
        items: List[Dict[str, Any]],
        table_name: str,
        column_mappings: Optional[Dict[str, str]] = None,
        object_mappings: Optional[Dict[str, str]] = None,
    ) -> Dict[str, DaxApiResponse]:
        """
        Convert multiple objects in a batch.

        Args:
            items: List of items to convert
            table_name: Target Power BI table name
            column_mappings: Optional column mappings
            object_mappings: Optional object mappings

        Returns:
            Dictionary mapping item names to DaxApiResponse
        """
        try:
            payload = {
                "items": items,
                "table_name": table_name,
                "column_mappings": column_mappings,
                "object_mappings": object_mappings,
                "use_rag": self.config.use_rag,
            }

            response = self._session.post(
                f"{self.config.base_url}/convert/batch",
                json=payload,
                timeout=self.config.timeout * 2,  # Double timeout for batch
            )

            results = {}
            if response.status_code == 200:
                data = response.json()
                for item in data.get("items", []):
                    results[item["name"]] = DaxApiResponse(
                        success=item.get("success", False),
                        dax_expression=item.get("dax_expression"),
                        original_expression=item.get("original_expression"),
                        error=item.get("error"),
                    )
            else:
                # Return error for all items
                for item in items:
                    results[item["name"]] = DaxApiResponse(
                        success=False,
                        dax_expression=None,
                        original_expression=item.get("expression"),
                        error=f"API error: {response.status_code}",
                    )

            return results

        except Exception as e:
            log_warning(f"DAX API batch call failed: {e}")
            results = {}
            for item in items:
                results[item["name"]] = DaxApiResponse(
                    success=False,
                    dax_expression=None,
                    original_expression=item.get("expression"),
                    error=str(e),
                )
            return results


# Singleton client instance
_dax_api_client: Optional[DaxApiClient] = None


def get_dax_api_client(config: Optional[DaxApiConfig] = None) -> DaxApiClient:
    """
    Get the singleton DAX API client instance.

    Args:
        config: Optional configuration

    Returns:
        DaxApiClient instance
    """
    global _dax_api_client

    if _dax_api_client is None or config is not None:
        _dax_api_client = DaxApiClient(config)

    return _dax_api_client
