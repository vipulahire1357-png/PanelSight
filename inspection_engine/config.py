"""Centralized typed configuration.

Importing this module or constructing default Settings never requires an API key.
The key is validated only when the live ABBY client is created (Settings.require_api_key).
"""
from __future__ import annotations

import os
import ssl
from pathlib import Path
from typing import Any, Literal, Mapping

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator

from .exceptions import ConfigError

# Settings field -> environment variable
ENV_MAP: dict[str, str] = {
    "api_key": "ABBY_API_KEY",
    "base_url": "ABBY_BASE_URL",
    "chat_path": "ABBY_CHAT_PATH",
    "auth_header": "ABBY_AUTH_HEADER",
    "auth_scheme": "ABBY_AUTH_SCHEME",
    "model": "ABBY_MODEL",
    "image_format": "ABBY_IMAGE_FORMAT",
    "json_mode": "ABBY_JSON_MODE",
    "json_mode_fallback": "ABBY_JSON_MODE_FALLBACK",
    "strict_schema": "ABBY_STRICT_SCHEMA",
    "reasoning_effort": "ABBY_REASONING_EFFORT",
    "temperature": "ABBY_TEMPERATURE",
    "max_output_tokens": "ABBY_MAX_OUTPUT_TOKENS",
    "verify_max_output_tokens": "ABBY_VERIFY_MAX_OUTPUT_TOKENS",
    "max_concurrency": "ABBY_MAX_CONCURRENCY",
    "max_retries": "ABBY_MAX_RETRIES",
    "timeout_s": "ABBY_TIMEOUT_S",
    "total_deadline_s": "ABBY_TOTAL_DEADLINE_S",
    "verify_ssl": "ABBY_VERIFY_SSL",
    "ca_bundle": "ABBY_CA_BUNDLE",
    "max_long_side": "MAX_LONG_SIDE",
    "jpeg_quality": "JPEG_QUALITY",
    "max_file_mb": "MAX_FILE_MB",
    "max_pixels": "MAX_PIXELS",
    "min_side_px": "MIN_SIDE_PX",
    "blur_threshold": "QUALITY_BLUR_THRESHOLD",
    "dark_threshold": "QUALITY_DARK_THRESHOLD",
    "bright_threshold": "QUALITY_BRIGHT_THRESHOLD",
    "clipped_fraction_threshold": "QUALITY_CLIPPED_FRACTION",
    "low_resolution_side": "QUALITY_LOW_RES_SIDE",
    "coord_tolerance": "COORD_TOLERANCE",
    "duplicate_iou": "DUPLICATE_IOU",
    "device_visibility_threshold": "DEVICE_VISIBILITY_THRESHOLD",
    "verify_max_calls": "VERIFY_MAX_CALLS",
    "verify_padding": "VERIFY_PADDING",
    "verify_upscale_to": "VERIFY_UPSCALE_TO",
    "output_dir": "OUTPUT_DIR",
    "export_source_bytes": "EXPORT_SOURCE_BYTES",
    "log_level": "LOG_LEVEL",
}

# Documented gateway capability status (see README "Gateway capabilities").
CAPABILITIES: dict[str, str] = {
    "chat_completions_endpoint": "verified in reference repository (/api/v1/chat/completions)",
    "abby_file_image_part": "verified in reference repository (type=file, raw base64 in url)",
    "json_object_mode": "verified in reference repository (response_format=json_object)",
    "strict_json_schema": "unverified - disabled by default (ABBY_STRICT_SCHEMA=false)",
    "reasoning_effort": "unverified - sent only if ABBY_REASONING_EFFORT is set",
    "thinking_budget": "unverified - not implemented",
    "implicit_caching": "unverified - cached tokens recorded only when reported in usage",
    "explicit_caching": "unsupported - no documented ABBY endpoint; not implemented",
    "token_usage": "reported by gateway in reference repository (prompt/completion tokens)",
}


class Settings(BaseModel):
    """Immutable engine configuration."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    api_key: SecretStr | None = None
    base_url: str = "https://api.abby.abb.com"
    chat_path: str = "/api/v1/chat/completions"
    auth_header: str = "Authorization"
    auth_scheme: str = "Bearer"
    model: str = "gemini-3.8-flash"
    image_format: Literal["abby_file"] = "abby_file"
    json_mode: bool = True
    json_mode_fallback: bool = True
    strict_schema: bool = False
    reasoning_effort: Literal["minimal", "low", "medium", "high"] | None = None
    temperature: float = Field(0.0, ge=0.0, le=2.0)
    max_output_tokens: int = Field(4096, ge=64, le=65536)
    verify_max_output_tokens: int = Field(512, ge=32, le=8192)
    max_concurrency: int = Field(3, ge=1, le=32)
    max_retries: int = Field(3, ge=0, le=10)
    timeout_s: float = Field(120.0, gt=0, le=900)
    total_deadline_s: float = Field(300.0, gt=0, le=7200)
    verify_ssl: bool = True
    ca_bundle: Path | None = None

    max_long_side: int = Field(2048, ge=256, le=8192)
    jpeg_quality: int = Field(88, ge=50, le=100)
    max_file_mb: float = Field(50.0, gt=0, le=500)
    max_pixels: int = Field(80_000_000, ge=10_000)
    min_side_px: int = Field(32, ge=1)

    # Provisional image-quality thresholds (calibrate on representative images).
    blur_threshold: float = Field(60.0, ge=0)
    dark_threshold: float = Field(50.0, ge=0, le=255)
    bright_threshold: float = Field(215.0, ge=0, le=255)
    clipped_fraction_threshold: float = Field(0.25, ge=0, le=1)
    low_resolution_side: int = Field(300, ge=1)

    coord_tolerance: float = Field(10.0, ge=0, le=100)
    duplicate_iou: float = Field(0.6, gt=0, le=1)
    device_visibility_threshold: float = Field(0.75, ge=0, le=1)

    verify_max_calls: int = Field(6, ge=0, le=50)
    verify_padding: float = Field(0.6, ge=0, le=5)
    verify_upscale_to: int = Field(512, ge=64, le=2048)

    output_dir: Path = Path("output")
    export_source_bytes: bool = True
    log_level: str = "INFO"

    @field_validator("base_url")
    @classmethod
    def _base_url(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if not v.startswith("https://"):
            raise ValueError("ABBY_BASE_URL must use https://")
        return v

    @field_validator("chat_path")
    @classmethod
    def _chat_path(cls, v: str) -> str:
        return "/" + v.strip().lstrip("/")

    @field_validator("auth_header")
    @classmethod
    def _auth_header(cls, v: str) -> str:
        v = v.strip()
        if not v or any(c in v for c in " :\r\n"):
            raise ValueError("ABBY_AUTH_HEADER must be a valid header name")
        return v

    @property
    def endpoint(self) -> str:
        return self.base_url + self.chat_path

    @property
    def max_file_bytes(self) -> int:
        return int(self.max_file_mb * 1024 * 1024)

    def has_api_key(self) -> bool:
        return bool(self.api_key and self.api_key.get_secret_value().strip())

    def require_api_key(self) -> str:
        if not self.has_api_key():
            raise ConfigError("ABBY_API_KEY is not set. Add it to .env (see .env.example).")
        key = self.api_key.get_secret_value().strip()  # type: ignore[union-attr]
        if key in {"api_key_here", "paste_your_abby_api_key_here", "changeme"}:
            raise ConfigError("ABBY_API_KEY still contains the placeholder value.")
        return key

    def tls_verify(self) -> bool | ssl.SSLContext:
        """TLS verification setting for httpx (corporate CA bundle supported)."""
        if self.ca_bundle is not None:
            if not Path(self.ca_bundle).is_file():
                raise ConfigError(f"ABBY_CA_BUNDLE not found: {self.ca_bundle}")
            return ssl.create_default_context(cafile=str(self.ca_bundle))
        return self.verify_ssl

    def secrets(self) -> list[str]:
        return [self.api_key.get_secret_value()] if self.has_api_key() else []  # type: ignore[union-attr]

    def redacted(self) -> dict[str, Any]:
        data = self.model_dump(mode="json")
        data["api_key"] = "set (hidden)" if self.has_api_key() else "NOT SET"
        data["endpoint"] = self.endpoint
        return data


def _find_env_file(explicit: str | Path | None) -> Path | None:
    if explicit is not None:
        path = Path(explicit)
        if not path.is_file():
            raise ConfigError(f"Environment file not found: {path}")
        return path
    candidate = Path.cwd() / ".env"
    return candidate if candidate.is_file() else None


def load_settings(
    env_file: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    use_dotenv: bool = True,
    **overrides: Any,
) -> Settings:
    """Load settings from .env (never modified) and process environment.

    Precedence: explicit overrides > process environment > .env file > defaults.
    Empty values are treated as unset.
    """
    raw: dict[str, Any] = {}
    if use_dotenv:
        path = _find_env_file(env_file)
        if path is not None:
            raw.update({k: v for k, v in dotenv_values(path).items() if v is not None})
    env = os.environ if environ is None else environ
    raw.update({k: v for k, v in env.items() if k in ENV_MAP.values()})

    values: dict[str, Any] = {}
    for field, var in ENV_MAP.items():
        if var in raw and str(raw[var]).strip() != "":
            values[field] = str(raw[var]).strip()
    values.update(overrides)
    try:
        return Settings(**values)
    except ValidationError as exc:
        problems = "; ".join(
            f"{ENV_MAP.get(str(e['loc'][0]), e['loc'][0])}: {e['msg']}" for e in exc.errors()
        )
        raise ConfigError(f"Invalid configuration: {problems}") from None
