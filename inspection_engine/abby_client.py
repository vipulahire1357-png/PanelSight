"""Reusable asynchronous ABBY gateway client.

Request contract (verified in the reference repository):
  POST {ABBY_BASE_URL}{ABBY_CHAT_PATH}, OpenAI-compatible chat completion body.
  Image part: {"type": "file", "url": <raw base64>, "mime_type", "media_type", "filename"}.
  JSON mode: "response_format": {"type": "json_object"}.
Response contract: choices[0].message.content (+ finish_reason), usage.*.

ABBY is the only provider. The client never switches provider or model.
"""
from __future__ import annotations

import asyncio
import base64
import email.utils
import logging
import math
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Sequence

import httpx

from .config import Settings
from .exceptions import (
    AbbyAuthError,
    AbbyEmptyResponseError,
    AbbyError,
    AbbyJsonModeUnsupportedError,
    AbbyModelError,
    AbbyNetworkError,
    AbbyRateLimitError,
    AbbyRequestError,
    AbbyResponseFormatError,
    AbbyServerError,
    AbbyTimeoutError,
    AbbyTruncatedError,
    DeadlineExceededError,
)
from .redaction import redact

log = logging.getLogger(__name__)

RETRYABLE_4XX = {408, 409, 425}
NON_RETRYABLE_5XX = {501, 505}
JSON_MODE_HINTS = ("response_format", "json_object", "json mode", "json_mode")
TRUNCATION_REASONS = {"length", "max_tokens", "max_output_tokens"}
MAX_BACKOFF_S = 20.0
MAX_RETRY_AFTER_S = 60.0


@dataclass(frozen=True)
class ImagePart:
    data: bytes
    mime_type: str = "image/jpeg"
    filename: str = "device.jpg"


@dataclass
class TokenUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_tokens: int | None = None
    reasoning_tokens: int | None = None
    total_tokens: int | None = None

    @property
    def reported(self) -> bool:
        return any(v is not None for v in (self.input_tokens, self.output_tokens, self.total_tokens))


@dataclass
class AbbyResponse:
    text: str
    finish_reason: str | None
    truncated: bool
    usage: TokenUsage
    latency_s: float
    attempts: int
    retries: int
    json_mode_used: bool
    status_code: int
    model: str | None = None
    raw_keys: list[str] = field(default_factory=list)


def _int_or_none(v: Any) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)) and math.isfinite(v) and v >= 0:
        return int(v)
    return None


def extract_usage(data: Any) -> TokenUsage:
    """Read provider-reported token usage. Missing values stay None (never estimated)."""
    usage = data.get("usage") if isinstance(data, dict) else None
    if not isinstance(usage, dict):
        return TokenUsage()
    prompt_details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
    completion_details = usage.get("completion_tokens_details") or usage.get("output_tokens_details") or {}
    cached = None
    if isinstance(prompt_details, dict):
        cached = _int_or_none(prompt_details.get("cached_tokens"))
    if cached is None:
        cached = _int_or_none(usage.get("cached_tokens", usage.get("cache_read_input_tokens")))
    reasoning = None
    if isinstance(completion_details, dict):
        reasoning = _int_or_none(completion_details.get("reasoning_tokens"))
    return TokenUsage(
        input_tokens=_int_or_none(usage.get("prompt_tokens", usage.get("input_tokens"))),
        output_tokens=_int_or_none(usage.get("completion_tokens", usage.get("output_tokens"))),
        cached_tokens=cached,
        reasoning_tokens=reasoning,
        total_tokens=_int_or_none(usage.get("total_tokens")),
    )


def extract_text(data: Any) -> str | None:
    """Read answer text from OpenAI-compatible response shapes used by ABBY."""
    if not isinstance(data, dict):
        return None
    choices = data.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message") or {}
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            return "".join(p.get("text", "") for p in content if isinstance(p, dict))
        if isinstance(content, str):
            return content
        if isinstance(first.get("text"), str):
            return first["text"]
        return None
    for key in ("output_text", "answer", "response", "content", "text"):
        value = data.get(key)
        if isinstance(value, str):
            return value
    return None


def extract_finish_reason(data: Any) -> str | None:
    if isinstance(data, dict):
        choices = data.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            reason = choices[0].get("finish_reason")
            return str(reason) if reason is not None else None
    return None


def error_message(response: httpx.Response) -> str:
    """Readable gateway error text."""
    try:
        data = response.json()
    except Exception:
        return " ".join(response.text.split())[:500]
    err = data.get("error") or data.get("detail") or data if isinstance(data, dict) else data
    if isinstance(err, dict):
        text = f"{err.get('message', '')} {err.get('details', '')} {err.get('type', '')}"
        return " ".join(text.split())[:500] or str(err)[:500]
    return " ".join(str(err).split())[:500]


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    value = value.strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = email.utils.parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        seconds = (when - datetime.now(timezone.utc)).total_seconds()
    return max(0.0, min(MAX_RETRY_AFTER_S, seconds))


class AbbyClient:
    """Async ABBY chat-completion client with retries, deadlines and bounded concurrency.

    One instance should be shared per event loop; its semaphore bounds all in-flight
    requests (primary extraction, verification and batch processing alike).
    """

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self._settings = settings
        self._key = settings.require_api_key()
        self._transport = transport
        self._sleep = sleep or asyncio.sleep
        self._rng = rng or random.Random()
        self._semaphore = asyncio.Semaphore(settings.max_concurrency)
        self._http: httpx.AsyncClient | None = None
        self._json_mode_rejected = False
        self.in_flight = 0
        self.max_in_flight = 0
        self.total_requests = 0

    # ---------------- lifecycle ----------------
    async def open(self) -> "AbbyClient":
        if self._http is None:
            s = self._settings
            self._http = httpx.AsyncClient(
                timeout=httpx.Timeout(s.timeout_s, connect=min(20.0, s.timeout_s)),
                verify=s.tls_verify(),
                transport=self._transport,
                limits=httpx.Limits(
                    max_connections=max(2, s.max_concurrency * 2),
                    max_keepalive_connections=s.max_concurrency,
                ),
                headers=self._headers(),
                follow_redirects=False,
            )
        return self

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def __aenter__(self) -> "AbbyClient":
        return await self.open()

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    @property
    def settings(self) -> Settings:
        return self._settings

    @property
    def json_mode_active(self) -> bool:
        return self._settings.json_mode and not self._json_mode_rejected

    def _headers(self) -> dict[str, str]:
        s = self._settings
        value = f"{s.auth_scheme} {self._key}".strip() if s.auth_scheme.strip() else self._key
        return {s.auth_header: value, "Content-Type": "application/json", "Accept": "application/json"}

    def _redact(self, text: object) -> str:
        return redact(text, [self._key])

    # ---------------- payload ----------------
    @staticmethod
    def image_part(image: ImagePart) -> dict[str, Any]:
        return {
            "type": "file",
            "url": base64.b64encode(image.data).decode("ascii"),
            "mime_type": image.mime_type,
            "media_type": image.mime_type,
            "filename": image.filename,
        }

    def build_payload(
        self,
        *,
        system: str,
        text: str,
        images: Sequence[ImagePart] = (),
        json_mode: bool,
        max_tokens: int | None = None,
        json_schema: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        s = self._settings
        content: list[dict[str, Any]] = [{"type": "text", "text": text}]
        content.extend(self.image_part(img) for img in images)
        payload: dict[str, Any] = {
            "model": s.model,
            "temperature": s.temperature,
            "max_tokens": max_tokens or s.max_output_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
        }
        if json_mode:
            if s.strict_schema and json_schema is not None:
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "panelsight", "schema": json_schema, "strict": True},
                }
            else:
                payload["response_format"] = {"type": "json_object"}
        if s.reasoning_effort:
            payload["reasoning_effort"] = s.reasoning_effort
        return payload

    # ---------------- request ----------------
    async def complete(
        self,
        *,
        system: str,
        text: str,
        images: Sequence[ImagePart] = (),
        max_tokens: int | None = None,
        json_schema: dict[str, Any] | None = None,
        deadline: float | None = None,
        max_attempts: int | None = None,
    ) -> AbbyResponse:
        """Send one chat completion with bounded retries. `deadline` is a time.monotonic() value."""
        if self._http is None:
            raise RuntimeError("AbbyClient is not open; use 'async with AbbyClient(...)'.")
        if max_attempts is not None and (type(max_attempts) is not int or max_attempts < 1):
            raise ValueError("max_attempts must be a positive integer")
        s = self._settings
        json_mode = self.json_mode_active
        attempts = retries = 0
        started = time.perf_counter()
        payload = None

        while True:
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0.05:
                raise self._finalize(
                    DeadlineExceededError("Total inspection deadline exceeded before request"),
                    attempts, retries, started,
                )
            if payload is None:
                payload = self.build_payload(system=system, text=text, images=images, json_mode=json_mode,
                                             max_tokens=max_tokens, json_schema=json_schema)
            remaining = None if deadline is None else max(0, deadline - time.monotonic())
            timeout = s.timeout_s if remaining is None else min(s.timeout_s, remaining)
            exc: AbbyError
            try:
                async with asyncio.timeout(remaining):
                    async with self._semaphore:
                        remaining = None if deadline is None else deadline - time.monotonic()
                        if remaining is not None and remaining <= 0:
                            raise DeadlineExceededError("Total inspection deadline exceeded in queue")
                        timeout = s.timeout_s if remaining is None else min(s.timeout_s, remaining)
                        attempts += 1
                        self.in_flight += 1
                        self.total_requests += 1
                        self.max_in_flight = max(self.max_in_flight, self.in_flight)
                        try:
                            response = await self._http.post(s.endpoint, json=payload, timeout=timeout)
                        finally:
                            self.in_flight -= 1
                classified = self._classify(response, json_mode)
                if classified is None:
                    return self._parse_success(response, attempts, retries, started, json_mode)
                exc = classified
            except TimeoutError:
                exc = DeadlineExceededError("Total inspection deadline exceeded while waiting for ABBY")
            except httpx.TimeoutException:
                exc = AbbyTimeoutError(f"ABBY request timed out after {timeout:.1f}s")
            except httpx.TransportError as err:
                exc = AbbyNetworkError(f"Network error contacting ABBY: {type(err).__name__}: {self._redact(err)}")
            except AbbyError as err:
                exc = err

            if max_attempts is not None and attempts >= max_attempts:
                raise self._finalize(exc, attempts, retries, started)
            if isinstance(exc, AbbyJsonModeUnsupportedError) and json_mode and s.json_mode_fallback:
                log.warning("ABBY rejected response_format=json_object; retrying with prompt-only JSON.")
                self._json_mode_rejected = True
                json_mode = False
                payload = None
                continue

            if not exc.retryable or retries >= s.max_retries:
                raise self._finalize(exc, attempts, retries, started)
            delay = self._backoff(retries, exc.retry_after)
            if deadline is not None and time.monotonic() + delay >= deadline:
                raise self._finalize(
                    DeadlineExceededError(f"Deadline would be exceeded while retrying: {exc}"),
                    attempts, retries, started,
                )
            retries += 1
            log.warning("ABBY transient failure (%s); retry %d/%d in %.1fs", exc.code, retries, s.max_retries, delay)
            await self._sleep(delay)

    def _finalize(self, exc: AbbyError, attempts: int, retries: int, started: float) -> AbbyError:
        exc.attempts = attempts
        exc.retries = retries
        exc.latency_s = time.perf_counter() - started
        return exc

    def _backoff(self, retries: int, retry_after: float | None) -> float:
        if retry_after is not None:
            return min(MAX_RETRY_AFTER_S, max(0.0, retry_after))
        base = min(MAX_BACKOFF_S, 1.0 * (2 ** retries))
        return min(MAX_BACKOFF_S, base + self._rng.uniform(0, base * 0.5))

    def _classify(self, response: httpx.Response, json_mode: bool) -> AbbyError | None:
        status = response.status_code
        if status == 200:
            return None
        msg = self._redact(error_message(response))
        if status in (401, 403):
            return AbbyAuthError(
                f"HTTP {status}: ABBY rejected the credentials (check ABBY_API_KEY, ABBY_AUTH_HEADER, "
                f"ABBY_AUTH_SCHEME). {msg}", status=status)
        if status == 429:
            err = AbbyRateLimitError(f"HTTP 429: ABBY rate limit. {msg}", status=status)
            err.retry_after = parse_retry_after(response.headers.get("Retry-After"))
            return err
        if status in RETRYABLE_4XX:
            return AbbyServerError(f"HTTP {status}: transient gateway error. {msg}", status=status)
        if status >= 500:
            if status in NON_RETRYABLE_5XX:
                return AbbyRequestError(f"HTTP {status}: {msg}", status=status)
            err = AbbyServerError(f"HTTP {status}: ABBY server error. {msg}", status=status)
            err.retry_after = parse_retry_after(response.headers.get("Retry-After"))
            return err
        low = msg.lower()
        if status in (400, 422) and json_mode and any(h in low for h in JSON_MODE_HINTS):
            return AbbyJsonModeUnsupportedError(f"HTTP {status}: JSON mode rejected. {msg}", status=status)
        if status in (400, 404, 422) and "model" in low:
            return AbbyModelError(f"HTTP {status}: model '{self._settings.model}' rejected. {msg}", status=status)
        if status == 404:
            return AbbyRequestError(f"HTTP 404: endpoint not found (check ABBY_CHAT_PATH). {msg}", status=status)
        return AbbyRequestError(f"HTTP {status}: {msg}", status=status)

    def _parse_success(
        self, response: httpx.Response, attempts: int, retries: int, started: float, json_mode: bool
    ) -> AbbyResponse:
        try:
            data = response.json()
        except ValueError:
            raise AbbyResponseFormatError("ABBY returned HTTP 200 with a non-JSON body", status=200) from None
        if not isinstance(data, dict):
            raise AbbyResponseFormatError("ABBY returned an unexpected response envelope", status=200)
        if "error" in data and "choices" not in data:
            raise AbbyResponseFormatError(f"ABBY returned an error body: {self._redact(str(data['error'])[:300])}", status=200)
        text = extract_text(data)
        finish = extract_finish_reason(data)
        truncated = (finish or "").lower() in TRUNCATION_REASONS
        if text is None or not text.strip():
            if truncated:
                raise AbbyTruncatedError(
                    "ABBY response was truncated before any content (raise ABBY_MAX_OUTPUT_TOKENS)", status=200)
            raise AbbyEmptyResponseError("ABBY returned an empty response", status=200)
        return AbbyResponse(
            text=text,
            finish_reason=finish,
            truncated=truncated,
            usage=extract_usage(data),
            latency_s=time.perf_counter() - started,
            attempts=attempts,
            retries=retries,
            json_mode_used=json_mode,
            status_code=200,
            model=data.get("model") if isinstance(data.get("model"), str) else None,
            raw_keys=sorted(data.keys()),
        )
