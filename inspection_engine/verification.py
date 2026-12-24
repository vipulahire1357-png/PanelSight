"""Optional adaptive targeted verification (Stage C).

Only observations with a valid box whose text is unreadable or ambiguous are verified.
Each one gets a padded crop from the original image with a thin red marker drawn
*outside* the target box (text stays visible), and a short OCR prompt.
Calls run concurrently, bounded by VERIFY_MAX_CALLS and the shared client semaphore.

Deterministic merge rules:
  verify ok + text, primary text null       -> resolved (adopt text, status ok)
  verify ok + text identical to primary     -> confirmed (status ok)
  verify ok + text different from primary   -> conflict (status ambiguous, both candidates kept)
  verify unreadable/ambiguous/occluded/null -> unresolved (no change)
  request or parse failure                  -> failed (no change)
Observations without a valid box are not cropped; they remain for human review.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Protocol, Sequence

import cv2
import numpy as np
from pydantic import ValidationError

from .abby_client import AbbyResponse, ImagePart
from .config import Settings
from .exceptions import AbbyError, ResponseParseError
from .prompts import SYSTEM_PROMPT, VERIFY_PROMPT, VERIFY_PROMPT_VERSION, verification_json_schema
from .schemas import Observation, PerceptionResult, VerificationRecord, VerificationResponse
from .validation import clean_text, parse_model_json

log = logging.getLogger(__name__)
MARKER_COLOR_RGB = (255, 0, 15)


class CompletionClient(Protocol):
    async def complete(self, *, system: str, text: str, images: Sequence[ImagePart] = (),
                       max_tokens: int | None = None, json_schema: dict | None = None,
                       deadline: float | None = None) -> AbbyResponse: ...


@dataclass
class VerificationOutcome:
    obs: Observation
    response: AbbyResponse | None
    parsed: VerificationResponse | None
    error: Exception | None
    crop_box: list[int]
    latency_s: float


def needs_verification(obs: Observation) -> bool:
    return obs.status in ("unreadable", "ambiguous") or (obs.text is None and obs.status != "occluded")


def select_candidates(result: PerceptionResult) -> tuple[list[Observation], list[Observation]]:
    """Return (croppable candidates, candidates without usable boxes) in deterministic order."""
    croppable, no_box = [], []
    for obs in result.observations():
        if obs.status == "occluded" or not needs_verification(obs):
            continue
        (croppable if obs.box_px is not None else no_box).append(obs)
    return croppable, no_box


def make_crop(rgb: np.ndarray, box_px: list[int], padding: float, upscale_to: int, max_side: int) -> tuple[bytes, list[int]]:
    """Padded crop around box_px with a thin marker outside the box. Returns (jpeg, crop_box)."""
    h, w = rgb.shape[:2]
    x0, y0, x1, y1 = box_px
    bw, bh = x1 - x0, y1 - y0
    px, py = max(8, round(bw * padding)), max(8, round(bh * padding))
    cx0, cy0 = max(0, x0 - px), max(0, y0 - py)
    cx1, cy1 = min(w, x1 + px), min(h, y1 + py)
    crop = np.ascontiguousarray(rgb[cy0:cy1, cx0:cx1].copy())
    ch, cw = crop.shape[:2]
    marker = max(1, round(max(cw, ch) / 300))
    off = marker + 1
    cv2.rectangle(crop, (max(0, x0 - cx0 - off), max(0, y0 - cy0 - off)),
                  (min(cw - 1, x1 - cx0 - 1 + off), min(ch - 1, y1 - cy0 - 1 + off)), MARKER_COLOR_RGB, marker)
    long_side = max(cw, ch)
    if long_side < upscale_to:
        f = min(4.0, upscale_to / long_side)
        crop = cv2.resize(crop, (round(cw * f), round(ch * f)), interpolation=cv2.INTER_CUBIC)
    elif long_side > max_side:
        f = max_side / long_side
        crop = cv2.resize(crop, (round(cw * f), round(ch * f)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", cv2.cvtColor(crop, cv2.COLOR_RGB2BGR),
                           [cv2.IMWRITE_JPEG_QUALITY, 95, cv2.IMWRITE_JPEG_SAMPLING_FACTOR, cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444])
    if not ok:
        raise ValueError("Failed to encode verification crop")
    return buf.tobytes(), [int(cx0), int(cy0), int(cx1), int(cy1)]


def parse_verification(text: str) -> VerificationResponse:
    data, _ = parse_model_json(text)
    parsed = VerificationResponse.model_validate({"id": data.get("id"), "status": str(data.get("status", "")).lower()})
    cleaned, _ = clean_text(parsed.id)
    return VerificationResponse(id=cleaned, status=parsed.status)


def merge_verification(obs: Observation, parsed: VerificationResponse | None, *, error: str | None = None,
                       crop_box: list[int] | None = None, latency_s: float | None = None) -> VerificationRecord:
    """Apply deterministic merge rules; preserves primary provenance."""
    record = VerificationRecord(outcome="unresolved", crop_box_px=crop_box,
                                latency_s=round(latency_s, 4) if latency_s is not None else None,
                                prompt_version=VERIFY_PROMPT_VERSION)
    if parsed is None:
        record.outcome = "failed"
        record.error = error or "verification failed"
    else:
        record.response_text = parsed.id
        record.response_status = parsed.status
        primary = obs.provenance.primary_text
        if parsed.status == "ok" and parsed.id is not None:
            if primary is None:
                record.outcome = "resolved"
                obs.text, obs.status, obs.candidates = parsed.id, "ok", []
            elif parsed.id == primary:
                record.outcome = "confirmed"
                obs.text, obs.status, obs.candidates = primary, "ok", []
            else:
                record.outcome = "conflict"
                obs.status = "ambiguous"
                obs.candidates = [primary, parsed.id]
        else:
            record.outcome = "unresolved"
            if parsed.id is not None and parsed.id != primary:
                obs.candidates = [c for c in [primary, parsed.id] if c is not None]
    obs.provenance.verification = record
    return record


async def verify_observations(
    result: PerceptionResult,
    rgb: np.ndarray,
    client: CompletionClient,
    settings: Settings,
    *,
    deadline: float | None = None,
) -> list[VerificationOutcome]:
    """Run targeted verification and merge results into `result` in place."""
    croppable, no_box = select_candidates(result)
    summary = result.verification
    summary.enabled = True
    summary.candidates = len(croppable) + len(no_box)
    for obs in no_box:
        obs.provenance.verification = VerificationRecord(outcome="skipped", reason="no_valid_box")
        summary.skipped += 1
    selected = croppable[: settings.verify_max_calls]
    for obs in croppable[settings.verify_max_calls:]:
        obs.provenance.verification = VerificationRecord(outcome="skipped", reason="call_limit")
        summary.skipped += 1
    if not selected:
        return []

    async def run(obs: Observation) -> VerificationOutcome:
        started = time.perf_counter()
        crop_box: list[int] = []
        try:
            data, crop_box = await asyncio.to_thread(
                make_crop, rgb, obs.box_px, settings.verify_padding, settings.verify_upscale_to, settings.max_long_side)
            response = await client.complete(
                system=SYSTEM_PROMPT, text=VERIFY_PROMPT,
                images=[ImagePart(data=data, mime_type="image/jpeg", filename=f"{obs.obs_id}.jpg")],
                max_tokens=settings.verify_max_output_tokens, json_schema=verification_json_schema(),
                deadline=deadline)
        except (AbbyError, ValueError) as exc:
            return VerificationOutcome(obs, None, None, exc, crop_box, time.perf_counter() - started)
        try:
            parsed = parse_verification(response.text)
        except (ResponseParseError, ValidationError) as exc:
            return VerificationOutcome(obs, response, None, exc, crop_box, time.perf_counter() - started)
        return VerificationOutcome(obs, response, parsed, None, crop_box, time.perf_counter() - started)

    # Bounded: at most verify_max_calls tasks; the client semaphore bounds in-flight requests.
    outcomes = await asyncio.gather(*(run(o) for o in selected))
    for out in outcomes:
        err = None
        if out.error is not None:
            err = str(getattr(out.error, "code", type(out.error).__name__))
            log.warning("Verification failed for %s: %s", out.obs.obs_id, err)
        record = merge_verification(out.obs, out.parsed, error=err, crop_box=out.crop_box or None,
                                    latency_s=out.latency_s)
        summary.calls += 1
        attr = {"resolved": "resolved", "confirmed": "confirmed", "conflict": "conflicts",
                "unresolved": "unresolved", "failed": "failed"}[record.outcome]
        setattr(summary, attr, getattr(summary, attr) + 1)
    return list(outcomes)
