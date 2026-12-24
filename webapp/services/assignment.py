"""Deterministic minimum-cost one-to-one assignment (Hungarian algorithm, O(n^3)).

Rectangular problems are padded with dummy rows/columns whose cost is the unmatched
cost, so a pair is only assigned when it is cheaper than leaving both sides
unmatched. Infeasible pairs use a large finite cost and are never returned.
No third-party solver is required.
"""
from __future__ import annotations

import math
from typing import Sequence

INFEASIBLE = 1e9


def _hungarian(cost: list[list[float]]) -> list[int]:
    n = len(cost)
    u = [0.0] * (n + 1)
    v = [0.0] * (n + 1)
    p = [0] * (n + 1)
    way = [0] * (n + 1)
    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [math.inf] * (n + 1)
        used = [False] * (n + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], math.inf, 0
            for j in range(1, n + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j] - 1e-12:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta - 1e-12:
                        delta = minv[j]
                        j1 = j
            for j in range(n + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    result = [-1] * n
    for j in range(1, n + 1):
        if p[j]:
            result[p[j] - 1] = j - 1
    return result


def assign(cost: Sequence[Sequence[float | None]], unmatched_cost: float) -> list[tuple[int, int]]:
    """cost[r][c] is None (or >= INFEASIBLE) for infeasible pairs. Returns sorted (r, c) pairs."""
    rows = len(cost)
    cols = len(cost[0]) if rows else 0
    if rows == 0 or cols == 0:
        return []
    n = rows + cols
    big = INFEASIBLE
    matrix = [[big] * n for _ in range(n)]
    for r in range(rows):
        for c in range(cols):
            value = cost[r][c]
            if value is not None and value < big:
                matrix[r][c] = float(value)
        for c in range(cols, n):
            matrix[r][c] = unmatched_cost if c - cols == r else big
    for r in range(rows, n):
        for c in range(cols):
            matrix[r][c] = unmatched_cost if r - rows == c else big
        for c in range(cols, n):
            matrix[r][c] = 0.0
    solution = _hungarian(matrix)
    pairs = []
    for r in range(rows):
        c = solution[r]
        if 0 <= c < cols and cost[r][c] is not None and cost[r][c] < big and cost[r][c] <= unmatched_cost * 2:
            pairs.append((r, c))
    return sorted(pairs)
