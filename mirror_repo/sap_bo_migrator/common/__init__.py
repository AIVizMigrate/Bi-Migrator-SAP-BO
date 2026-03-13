"""Common utilities for SAP BO Migrator."""

from .logging_service import (
    LoggingService,
    get_logging_service,
    SapBoLoggingService,
    sap_bo_logging_service,
    initialize_sap_bo_logging_function,
    set_sap_bo_task_info,
    sap_bo_logging_helper,
    logging_helper,
    set_task_info,
)
from .log_utils import (
    configure_logging,
    log_info,
    log_warning,
    log_error,
    log_debug,
)
from .xml_helpers import (
    parse_xml_file,
    parse_xml_string,
    get_element_text,
    get_element_attr,
    find_elements,
)
from .deduplication import (
    TableDeduplicator,
    DeduplicationResult,
    deduplicate_measures_for_table,
)
from .websocket_client import (
    set_websocket_post_function,
    set_task_info as ws_set_task_info,
    increment_progress,
    get_progress,
    post_websocket_data,
    logging_helper as ws_logging_helper,
    send_sap_bo_progress,
    send_sap_bo_error,
    send_sap_bo_completion,
    send_conversion_progress,
)

__all__ = [
    # Logging service
    "LoggingService",
    "get_logging_service",
    "SapBoLoggingService",
    "sap_bo_logging_service",
    "initialize_sap_bo_logging_function",
    "set_sap_bo_task_info",
    "sap_bo_logging_helper",
    "logging_helper",
    "set_task_info",
    # Log utilities
    "configure_logging",
    "log_info",
    "log_warning",
    "log_error",
    "log_debug",
    # XML helpers
    "parse_xml_file",
    "parse_xml_string",
    "get_element_text",
    "get_element_attr",
    "find_elements",
    # Deduplication
    "TableDeduplicator",
    "DeduplicationResult",
    "deduplicate_measures_for_table",
    # WebSocket client
    "set_websocket_post_function",
    "ws_set_task_info",
    "increment_progress",
    "get_progress",
    "post_websocket_data",
    "ws_logging_helper",
    "send_sap_bo_progress",
    "send_sap_bo_error",
    "send_sap_bo_completion",
    "send_conversion_progress",
]
