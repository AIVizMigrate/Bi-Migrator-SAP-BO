"""
Enhanced Logging Service for SAP BO Migrator.

Provides real-time progress tracking and logging capabilities,
compatible with WebSocket-based frontend updates.
Matches the Tableau migrator pattern for consistent frontend integration.
"""

import json
import logging
import datetime
from typing import Callable, Optional, Protocol, Dict, Any
from dataclasses import dataclass
from enum import Enum

from .log_utils import get_logger

# Get the logger instance
logger = get_logger()


class LogFunction(Protocol):
    """
    Default function signature for the custom logging function.
    This function should take data as extra kwargs.
    """

    def __call__(self, *, data: dict[str, str]) -> None: ...


class LogLevel(Enum):
    """Log level enumeration."""
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    SUCCESS = "SUCCESS"


@dataclass
class ProgressMessage:
    """Structure for progress messages."""
    task_id: str
    message: str
    progress: Optional[float] = None
    log_type: str = "INFO"
    phase: Optional[str] = None
    details: Optional[dict] = None


class SapBoLoggingService:
    """
    Enhanced service to manage logging for SAP BO migration with progress tracking and WebSocket integration.

    Matches the Tableau migrator pattern for consistent frontend integration.
    """

    def __init__(self):
        self._logger: LogFunction = None
        self._task_progress = {}
        self._websocket_enabled = False
        self._current_task_id = None
        self._total_steps = 12  # Default: 12 steps like Tableau
        self._phase_weights = {
            "parsing": (0, 25),
            "extraction": (25, 50),
            "conversion": (50, 75),
            "generation": (75, 100),
        }

    @staticmethod
    def _default_message(*, data: dict[str, str]) -> None:
        """
        Default messaging function.
        This function should take a data as a dictionary.
        """
        if not data:
            data = {}
        logger.info(f"SAP BO Migration: {json.dumps(data, indent=2, default=str)}")

    def initialize_logger(self, func: LogFunction) -> None:
        """
        Initialize a custom logging function.
        This function should take data as kwargs which should match the default function.
        """
        self._logger = func
        logger.info(f"SAP BO migrator logger initialized with custom function: {func.__name__}.")

    def enable_websocket_logging(self, enabled: bool = True) -> None:
        """Enable or disable WebSocket logging."""
        self._websocket_enabled = enabled
        logger.info(f"WebSocket logging {'enabled' if enabled else 'disabled'}")

    def set_task_info(self, task_id: str, total_steps: int = 12) -> None:
        """Set task information for progress tracking."""
        self._current_task_id = task_id
        self._total_steps = total_steps
        self._task_progress[task_id] = 0
        logger.info(f"Task initialized: {task_id} with {total_steps} steps")

    def _set_task_progress(self, task_id: str, progress: float = 0) -> Dict[str, float]:
        """Set progress for a specific task."""
        self._task_progress[task_id] = min(100, max(0, progress))
        return self._task_progress

    def increment_progress(self, task_id: str, value: float = 1) -> 'SapBoLoggingService':
        """Increment progress for specific task."""
        if task_id not in self._task_progress:
            self._task_progress[task_id] = 0

        self._task_progress[task_id] += round(value, 1)
        self._task_progress[task_id] = min(100, max(self._task_progress[task_id], 0))
        return self

    def get_progress(self, task_id: str = None) -> float:
        """Get current progress for task."""
        if task_id is None:
            task_id = self._current_task_id
        return self._task_progress.get(task_id, 0)

    def handle_message(
            self, *,
            log_type: str = "INFO",
            task_id: str = None,
            message: str,
            progress: int = None,
            increment: float = None,
            universe_name: str = None,
            step_name: str = None,
            phase: str = None,
            **kwargs
    ) -> None:
        """Handle log message with progress tracking and WebSocket integration."""

        # Use current task if none specified
        if task_id is None:
            task_id = self._current_task_id

        if not task_id:
            task_id = "default_task"

        # Handle progress updates
        if increment:
            self.increment_progress(task_id, increment)
            progress = self._task_progress.get(task_id, 0)

        if progress is not None:
            self._set_task_progress(task_id, progress)

        # Get current progress
        current_progress = progress or self.get_progress(task_id)

        # Determine status based on progress and log type
        if log_type.upper() == 'ERROR':
            status = 'failed'
        elif current_progress >= 100:
            status = 'success'
        else:
            status = 'running'

        # Create comprehensive message data
        message_data = {
            'task_id': task_id,
            'log_type': log_type,
            'level': log_type.upper(),
            'message': message,
            'progress': current_progress,
            'status': status,
            'timestamp': datetime.datetime.now().isoformat(),
            'migration_type': 'sap_bo',
            **kwargs
        }

        # Add SAP BO-specific information
        if universe_name:
            message_data['universe_name'] = universe_name

        if step_name:
            message_data['step_name'] = step_name

        if phase:
            message_data['phase'] = phase

        # Send through configured logger or default
        if self._logger:
            return self._logger(data=message_data)
        return self._default_message(data=message_data)

    def log_universe_info(self, universe_name: str, task_id: str = None, **kwargs) -> None:
        """Log universe-specific information."""
        self.handle_message(
            log_type="INFO",
            task_id=task_id,
            message=f"Processing SAP BO universe: {universe_name}",
            universe_name=universe_name,
            **kwargs
        )

    def log_step_start(self, step_name: str, step_number: int = None, task_id: str = None, progress: int = None, **kwargs) -> None:
        """Log the start of a migration step."""
        message = f"Starting step: {step_name}"
        if step_number:
            message = f"Step {step_number}: {step_name}"

        self.handle_message(
            log_type="INFO",
            task_id=task_id,
            message=message,
            step_name=step_name,
            step_number=step_number,
            progress=progress,
            **kwargs
        )

    def log_step_complete(self, step_name: str, step_number: int = None, task_id: str = None, progress: int = None, **kwargs) -> None:
        """Log the completion of a migration step."""
        message = f"Completed step: {step_name}"
        if step_number:
            message = f"Step {step_number} completed: {step_name}"

        self.handle_message(
            log_type="INFO",
            task_id=task_id,
            message=message,
            step_name=step_name,
            step_number=step_number,
            progress=progress,
            **kwargs
        )

    def log_phase_progress(
        self,
        phase: str,
        phase_progress: float,
        message: str,
        task_id: str = None,
        **kwargs
    ) -> None:
        """
        Log progress within a migration phase.

        Args:
            phase: Current migration phase (parsing, extraction, conversion, generation)
            phase_progress: Progress percentage within the phase (0-100)
            message: Log message
            task_id: Task identifier
            **kwargs: Additional metadata
        """
        # Calculate actual progress based on phase weights
        if phase in self._phase_weights:
            phase_start, phase_end = self._phase_weights[phase]
            phase_range = phase_end - phase_start
            actual_progress = phase_start + (phase_progress / 100 * phase_range)
        else:
            actual_progress = phase_progress

        self.handle_message(
            log_type="INFO",
            task_id=task_id,
            message=message,
            progress=int(actual_progress),
            phase=phase,
            **kwargs
        )

    def log_file_generated(self, file_path: str, file_type: str = None, task_id: str = None, **kwargs) -> None:
        """Log file generation with enhanced metadata."""
        message = f"Generated file: {file_path}"
        if file_type:
            message = f"Generated {file_type}: {file_path}"

        self.handle_message(
            log_type="INFO",
            task_id=task_id,
            message=message,
            file_path=file_path,
            file_type=file_type,
            operation="file_generated",
            **kwargs
        )

    def log_conversion_progress(
        self,
        calculation_name: str,
        calculation_index: int,
        total_calculations: int,
        conversion_method: str = "rule-based",
        table_name: str = None,
        task_id: str = None,
        **kwargs
    ) -> None:
        """
        Log calculation conversion progress with AI tracking.

        Args:
            calculation_name: Name of the calculation being converted
            calculation_index: Current calculation index
            total_calculations: Total number of calculations
            conversion_method: "AI" or "rule-based"
            table_name: Name of the table containing the calculation
            task_id: Task identifier
            **kwargs: Additional metadata
        """
        # Calculate progress within conversion phase (50-75%)
        conversion_progress = 50 + int((calculation_index / max(total_calculations, 1)) * 25)

        message = f"Calculation {calculation_index}/{total_calculations} - '{calculation_name}' being converted using {conversion_method}"

        self.handle_message(
            log_type="INFO",
            task_id=task_id,
            message=message,
            progress=conversion_progress,
            phase="conversion",
            calculation_name=calculation_name,
            calculation_index=calculation_index,
            total_calculations=total_calculations,
            conversion_method=conversion_method,
            table_name=table_name,
            **kwargs
        )

    def log_error(self, error_message: str, exception: Exception = None, task_id: str = None, **kwargs) -> None:
        """Log error with enhanced error tracking."""
        message_data = {
            'log_type': 'ERROR',
            'task_id': task_id or self._current_task_id,
            'message': error_message,
            'error_type': type(exception).__name__ if exception else 'Unknown',
            **kwargs
        }

        if exception:
            message_data['exception_details'] = str(exception)

        self.handle_message(**message_data)

    def log_settings_info(self, settings: Dict[str, Any], task_id: str = None, **kwargs) -> None:
        """Log settings information for debugging."""
        self.handle_message(
            log_type="INFO",
            task_id=task_id,
            message="Migration settings configured",
            settings_summary={
                'dax_api_enabled': settings.get('dax_api', {}).get('enabled', False),
                'output_format': settings.get('output', {}).get('format', 'tmdl'),
            },
            **kwargs
        )

    def get_task_summary(self, task_id: str = None) -> Dict[str, Any]:
        """Get summary information for a task."""
        if task_id is None:
            task_id = self._current_task_id

        return {
            'task_id': task_id,
            'progress': self.get_progress(task_id),
            'total_steps': self._total_steps,
            'websocket_enabled': self._websocket_enabled
        }


# Module-level instance
sap_bo_logging_service = SapBoLoggingService()


# Convenience functions for initialization
def initialize_sap_bo_logging_function(func: Callable[[str], None]) -> None:
    """Initialize custom logging function for SAP BO migration."""
    sap_bo_logging_service.initialize_logger(func)


def set_sap_bo_task_info(task_id: str, total_steps: int = 12) -> None:
    """Set task information for SAP BO migration progress tracking."""
    sap_bo_logging_service.set_task_info(task_id, total_steps)


def sap_bo_logging_helper(
    message: str,
    progress: int = None,
    message_type: str = 'info',
    task_id: str = None,
    phase: str = None,
    **kwargs
) -> None:
    """
    Enhanced logging helper for SAP BO migration.

    Args:
        message: Log message
        progress: Progress percentage (0-100)
        message_type: Type of message ('info', 'warning', 'error')
        task_id: Task identifier
        phase: Current migration phase
        **kwargs: Additional metadata
    """
    sap_bo_logging_service.handle_message(
        log_type=message_type.upper(),
        task_id=task_id,
        message=message,
        progress=progress,
        phase=phase,
        **kwargs
    )


# Legacy LoggingService class for backward compatibility
class LoggingService:
    """
    Centralized logging service for migration progress tracking.

    Supports callback-based logging for WebSocket integration.
    Can be used as singleton or instantiated with task-specific settings.
    """

    _instance: Optional["LoggingService"] = None
    _callback: Optional[Callable] = None

    def __new__(cls, job_id: Optional[str] = None, callback: Optional[Callable] = None) -> "LoggingService":
        # If called with arguments, create a task-specific instance (not singleton)
        if job_id is not None or callback is not None:
            instance = super().__new__(cls)
            instance._is_task_instance = True
            return instance
        # Otherwise return singleton
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._is_task_instance = False
        return cls._instance

    def __init__(self, job_id: Optional[str] = None, callback: Optional[Callable] = None):
        # Avoid re-initializing singleton
        if hasattr(self, '_initialized') and self._initialized and not getattr(self, '_is_task_instance', False):
            return

        self._initialized = True
        self._current_progress: dict[str, float] = {}
        self._job_id = job_id
        self._task_callback = callback
        self._phase_weights = {
            "parsing": (0, 25),
            "extraction": (25, 50),
            "conversion": (50, 75),
            "generation": (75, 100),
        }

    @classmethod
    def initialize_callback(cls, callback: Callable) -> None:
        """Initialize the logging callback function."""
        cls._callback = callback
        # Also initialize the enhanced service
        sap_bo_logging_service.initialize_logger(callback)
        logger.info("Logging callback initialized")

    @classmethod
    def get_callback(cls) -> Optional[Callable]:
        """Get the current logging callback."""
        return cls._callback

    def log(
        self,
        task_id: str,
        message: str,
        progress: Optional[float] = None,
        log_type: str = "INFO",
        phase: Optional[str] = None,
        **kwargs,
    ) -> None:
        """Log a message with optional progress update."""
        # Use enhanced logging service
        sap_bo_logging_service.handle_message(
            log_type=log_type,
            task_id=task_id,
            message=message,
            progress=int(progress) if progress else None,
            phase=phase,
            **kwargs
        )

    def log_info(self, task_id: str, message: str, **kwargs) -> None:
        """Log an info message."""
        self.log(task_id, message, log_type="INFO", **kwargs)

    def log_warning(self, task_id: str, message: str, **kwargs) -> None:
        """Log a warning message."""
        self.log(task_id, message, log_type="WARNING", **kwargs)

    def log_error(self, task_id: str, message: str, **kwargs) -> None:
        """Log an error message."""
        self.log(task_id, message, log_type="ERROR", **kwargs)

    def log_success(self, task_id: str, message: str, **kwargs) -> None:
        """Log a success message."""
        self.log(task_id, message, log_type="SUCCESS", **kwargs)

    def log_progress(
        self,
        task_id: str,
        message: str,
        progress: float,
        phase: Optional[str] = None,
        **kwargs,
    ) -> None:
        """Log a progress update."""
        self.log(task_id, message, progress=progress, phase=phase, **kwargs)

    def get_progress(self, task_id: str) -> float:
        """Get current progress for a task."""
        return sap_bo_logging_service.get_progress(task_id)

    def reset_progress(self, task_id: str) -> None:
        """Reset progress for a task."""
        self._current_progress.pop(task_id, None)

    def log_phase(
        self,
        phase: str,
        progress: float,
        message: str,
        **kwargs,
    ) -> None:
        """Log a migration phase with progress."""
        task_id = self._job_id or "default"
        sap_bo_logging_service.log_phase_progress(
            phase=phase,
            phase_progress=progress,
            message=message,
            task_id=task_id,
            **kwargs
        )

        # Call task-specific callback if set
        if self._task_callback:
            try:
                actual_progress = sap_bo_logging_service.get_progress(task_id)
                self._task_callback(phase, int(actual_progress), message)
            except Exception as e:
                logger.error(f"Error in task callback: {e}")


# Global singleton instance
_logging_service: Optional[LoggingService] = None


def get_logging_service() -> LoggingService:
    """Get the global logging service instance."""
    global _logging_service
    if _logging_service is None:
        _logging_service = LoggingService()
    return _logging_service


def initialize_logging_function(callback: Callable) -> None:
    """
    Initialize the logging callback function.

    This is the public API for setting up WebSocket integration.

    Args:
        callback: Function to receive log messages
    """
    LoggingService.initialize_callback(callback)


# Re-export for consistent API
logging_helper = sap_bo_logging_helper
set_task_info = set_sap_bo_task_info
