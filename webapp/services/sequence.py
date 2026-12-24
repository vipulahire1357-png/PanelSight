"""Module E - geometry-constrained, order-preserving sequence alignment.

Expected position groups E_1..E_n (approved, left to right) are aligned with observed
position groups O_1..O_m (left to right in the inspection device frame) by monotonic
dynamic programming (an edit distance whose substitution cost is geometric):

    c(i, j) = |u(E_i) - (u(O_j) - delta)| / tol_u(E_i)     admissible when c <= gate
    gap cost g = gate / 2  (so an admissible pair is never cheaper as two gaps)

D[i][j] = min(D[i-1][j-1] + c(i, j), D[i-1][j] + g, D[i][j-1] + g). Ties prefer a pair,
then a deletion, then an insertion, which makes the result deterministic. OCR text is
not part of the cost: identities are compared only after the physical alignment, so
[A, B, C, D] vs [A, C, D] leaves B unaligned instead of shifting C and D.

delta is a bounded per-row offset (device-box bias), estimated as the median residual of
pairs inside tolerance after a first pass and limited to +/- max_row_offset_u.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class AlignedPair:
    expected: int | None
    observed: int | None
    cost: float | None


def align(expected_u: Sequence[float], tol_u: Sequence[float], observed_u: Sequence[float], *, gate: float,
          offset: float = 0.0) -> list[AlignedPair]:
    n, m = len(expected_u), len(observed_u)
    g = gate / 2.0
    inf = float("inf")
    d = [[inf] * (m + 1) for _ in range(n + 1)]
    back = [[None] * (m + 1) for _ in range(n + 1)]
    d[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            if i == 0 and j == 0:
                continue
            best, move = inf, None
            if i > 0 and j > 0:
                c = abs(expected_u[i - 1] - (observed_u[j - 1] - offset)) / tol_u[i - 1]
                if c <= gate and d[i - 1][j - 1] + c < best - 1e-12:
                    best, move = d[i - 1][j - 1] + c, ("pair", c)
            if i > 0 and d[i - 1][j] + g < best - 1e-12:
                best, move = d[i - 1][j] + g, ("del", None)
            if j > 0 and d[i][j - 1] + g < best - 1e-12:
                best, move = d[i][j - 1] + g, ("ins", None)
            d[i][j], back[i][j] = best, move
    out = []
    i, j = n, m
    while i > 0 or j > 0:
        kind, c = back[i][j]
        if kind == "pair":
            out.append(AlignedPair(i - 1, j - 1, round(c, 6)))
            i, j = i - 1, j - 1
        elif kind == "del":
            out.append(AlignedPair(i - 1, None, None))
            i -= 1
        else:
            out.append(AlignedPair(None, j - 1, None))
            j -= 1
    return list(reversed(out))


def align_with_offset(expected_u, tol_u, observed_u, *, gate: float, max_offset: float):
    """Two-pass alignment; returns (pairs, applied_offset). The offset is the median residual of
    the admissible first-pass pairs when they agree within half the smallest tolerance and the
    shift does not exceed max_offset; otherwise no offset is applied."""
    first = align(expected_u, tol_u, observed_u, gate=gate)
    pairs = [p for p in first if p.expected is not None and p.observed is not None]
    residuals = [observed_u[p.observed] - expected_u[p.expected] for p in pairs]
    if len(residuals) < 2 or max_offset <= 0:
        return first, 0.0
    delta = statistics.median(residuals)
    # Only a consistent, bounded shift of the whole row is a device-box bias. Larger or
    # inconsistent residuals are real deviations and are never absorbed.
    spread = max(abs(r - delta) for r in residuals)
    if abs(delta) < 1e-9 or abs(delta) > max_offset or spread > min(tol_u) / 2:
        return first, 0.0
    second = align(expected_u, tol_u, observed_u, gate=gate, offset=delta)
    return second, round(delta, 6)


def group_positions(items: list, key_u, key_w, merge: float) -> list[list]:
    """Group observations that share an indistinguishable horizontal position."""
    groups: list[list] = []
    for item in sorted(items, key=lambda i: (key_u(i), getattr(i, "obs_id", ""))):
        if groups:
            last = groups[-1]
            ref = sum(key_u(i) for i in last) / len(last)
            width = (sum(key_w(i) for i in last) / len(last) + key_w(item)) / 2
            if abs(key_u(item) - ref) < merge * width:
                last.append(item)
                continue
        groups.append([item])
    return groups

def align_terminal_row(expected_u, observed_u):
    """Order-preserving terminal matching tolerant of sleeve and device-box shifts."""
    pairs,offset=align_with_offset(expected_u,[.09]*len(expected_u),observed_u,gate=1.5,max_offset=.04)
    if len(expected_u)!=len(observed_u) or not expected_u:
        return pairs,offset
    if all(p.expected is not None and p.observed is not None for p in pairs):
        return pairs,offset
    # Equal, independently associated rows can use their physical order when
    # their relative spacing agrees after a modest row translation.
    shifts=[o-e for e,o in zip(expected_u,observed_u)]
    shift=statistics.median(shifts)
    if abs(shift)<=.35 and max(abs(v-shift) for v in shifts)<=.18:
        return [AlignedPair(i,i,round(abs(v-shift),6)) for i,v in enumerate(shifts)],shift
    return pairs,offset
