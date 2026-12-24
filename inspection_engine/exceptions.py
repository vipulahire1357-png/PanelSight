"""Exception hierarchy. Messages must never contain credentials."""
from __future__ import annotations


class PanelSightError(Exception):
    """Base class for all engine errors."""

    code = "panelsight_error"
    retryable = False


class ConfigError(PanelSightError):
    code = "config_error"


class ImageValidationError(PanelSightError):
    code = "image_invalid"


class ImageRecaptureRequired(ImageValidationError):
    code = "recapture_required"


class ResponseParseError(PanelSightError):
    code = "response_parse_error"


class AbbyError(PanelSightError):
    """Base class for ABBY gateway errors."""

    code = "abby_error"

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.attempts = 0
        self.retries = 0
        self.latency_s = 0.0
        self.retry_after: float | None = None


class AbbyAuthError(AbbyError):
    code = "abby_auth_error"


class AbbyModelError(AbbyError):
    code = "abby_model_error"


class AbbyRequestError(AbbyError):
    code = "abby_request_error"


class AbbyJsonModeUnsupportedError(AbbyRequestError):
    code = "abby_json_mode_unsupported"


class AbbyRateLimitError(AbbyError):
    code = "abby_rate_limited"
    retryable = True


class AbbyServerError(AbbyError):
    code = "abby_server_error"
    retryable = True


class AbbyTimeoutError(AbbyError):
    code = "abby_timeout"
    retryable = True


class AbbyNetworkError(AbbyError):
    code = "abby_network_error"
    retryable = True


class AbbyEmptyResponseError(AbbyError):
    code = "abby_empty_response"
    retryable = True


class AbbyTruncatedError(AbbyError):
    code = "abby_response_truncated"


class AbbyResponseFormatError(AbbyError):
    code = "abby_response_format_error"


class DeadlineExceededError(AbbyError):
    code = "deadline_exceeded"
