"""
Logging utilities for SAP BO Migrator.

Provides standard logging configuration and helper functions.
"""

import logging
import sys
from typing import Optional

# Module-level logger
_logger: Optional[logging.Logger] = None


def configure_logging(
    component_name: str = "sap_bo_migrator",
    level: int = logging.INFO,
    log_format: Optional[str] = None,
) -> logging.Logger:
    """
    Configure logging for the migrator.

    Args:
        component_name: Name of the component for the logger
        level: Logging level
        log_format: Custom log format string

    Returns:
        Configured logger instance
    """
    global _logger

    if log_format is None:
        log_format = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"

    # Create logger
    logger = logging.getLogger(component_name)
    logger.setLevel(level)

    # Remove existing handlers to avoid duplicates
    logger.handlers.clear()

    # Create console handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)

    # Create formatter
    formatter = logging.Formatter(log_format)
    console_handler.setFormatter(formatter)

    # Add handler to logger
    logger.addHandler(console_handler)

    _logger = logger
    return logger


def get_logger() -> logging.Logger:
    """Get the configured logger, creating one if needed."""
    global _logger
    if _logger is None:
        _logger = configure_logging()
    return _logger


def log_info(message: str) -> None:
    """Log an info message."""
    get_logger().info(message)


def log_warning(message: str) -> None:
    """Log a warning message."""
    get_logger().warning(message)


def log_error(message: str, exception: Optional[Exception] = None) -> None:
    """Log an error message with optional exception."""
    logger = get_logger()
    if exception:
        logger.error(f"{message}: {exception}", exc_info=True)
    else:
        logger.error(message)


def log_debug(message: str) -> None:
    """Log a debug message."""
    get_logger().debug(message)


def log_file_generated(file_path: str) -> None:
    """Log that a file was generated."""
    get_logger().info(f"Generated: {file_path}")


def log_phase_start(phase_name: str) -> None:
    """Log the start of a migration phase."""
    get_logger().info(f"{'=' * 50}")
    get_logger().info(f"Starting phase: {phase_name}")
    get_logger().info(f"{'=' * 50}")


def log_phase_end(phase_name: str) -> None:
    """Log the end of a migration phase."""
    get_logger().info(f"Completed phase: {phase_name}")
    get_logger().info(f"{'-' * 50}")
