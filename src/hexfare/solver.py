"""Bounded maximum-cardinality, minimum-pickup assignment proposal."""

from hexfare.core.effects import Solve
from hexfare.core.events import BatchResult


def solve(job: Solve) -> BatchResult:
    try:
        import numpy as np
        from scipy.optimize import linear_sum_assignment
    except ImportError as exc:
        raise RuntimeError("batch policy requires: uv sync --extra matching") from exc
    riders = sorted(job.requests)
    drivers = sorted({edge[1] for edge in job.edges})
    if not riders or not drivers:
        return BatchResult(job.job_id, ())
    r_pos, d_pos = {v: i for i, v in enumerate(riders)}, {v: i for i, v in enumerate(drivers)}
    maximum = max(edge[3] for edge in job.edges)
    penalty = (len(riders) + 1) * (maximum + 1)
    costs = np.full((len(riders), len(drivers) + len(riders)), 2 * penalty, dtype=np.int64)
    for row in range(len(riders)):
        costs[row, len(drivers) + row] = penalty
    revisions = {}
    for rider, driver, rev, cost in job.edges:
        costs[r_pos[rider], d_pos[driver]] = cost
        revisions[rider, driver] = rev
    rows, cols = linear_sum_assignment(costs)
    pairs = tuple(
        (riders[r], drivers[c], revisions[riders[r], drivers[c]])
        for r, c in zip(rows.tolist(), cols.tolist(), strict=True)
        if c < len(drivers) and (riders[r], drivers[c]) in revisions
    )
    return BatchResult(job.job_id, pairs)
