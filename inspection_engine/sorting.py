"""Deterministic spatial ordering and observation identifiers.

Rows are sorted independently, left-to-right by box center x (ties: center y, then
original response order). OCR text is never used for ordering. Observations without a
valid box cannot be placed spatially; they are kept after the sorted ones in response
order and remain flagged for review.

Observation IDs (DEVICE, DEVICE_ID, U01.., L01.., X01..) identify observations only;
they are not verified electrical terminal positions.
"""
from __future__ import annotations

from .coordinates import center
from .schemas import Observation, PerceptionResult

ROW_PREFIX = {"upper": "U", "lower": "L", "unassigned": "X"}


def sort_row(observations: list[Observation]) -> list[Observation]:
    indexed = list(enumerate(observations))

    def key(item: tuple[int, Observation]) -> tuple:
        idx, obs = item
        if obs.box_px is None:
            return (1, 0.0, 0.0, idx)
        cx, cy = center(obs.box_px)
        return (0, cx, cy, idx)

    return [obs for _, obs in sorted(indexed, key=key)]


def assign_ids(observations: list[Observation], prefix: str) -> None:
    width = max(2, len(str(len(observations))))
    for i, obs in enumerate(observations, start=1):
        obs.obs_id = f"{prefix}{i:0{width}d}"


def sort_and_number(result: PerceptionResult) -> None:
    """Sort rows in place and assign deterministic observation IDs."""
    result.upper = sort_row(result.upper)
    result.lower = sort_row(result.lower)
    result.unassigned = sort_row(result.unassigned)
    assign_ids(result.upper, ROW_PREFIX["upper"])
    assign_ids(result.lower, ROW_PREFIX["lower"])
    assign_ids(result.unassigned, ROW_PREFIX["unassigned"])
    if result.device is not None:
        result.device.obs_id = "DEVICE"
    if result.device_id is not None:
        result.device_id.obs_id = "DEVICE_ID"
