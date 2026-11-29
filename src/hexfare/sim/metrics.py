"""Outcome denominators and conditional wait statistics for bounded experiments."""

from collections import Counter


def quantiles(values):
    values = sorted(values)
    if not values:
        return {"mean": None, "p50": None, "p95": None, "max": None, "count": 0}

    def percentile(fraction):
        position = (len(values) - 1) * fraction
        lower = int(position)
        upper = min(lower + 1, len(values) - 1)
        return values[lower] + (values[upper] - values[lower]) * (position - lower)

    return {
        "count": len(values),
        "mean": sum(values) / len(values),
        "p50": percentile(0.5),
        "p95": percentile(0.95),
        "max": values[-1],
    }


def summarize(actor, demand, journeys, duration_us):
    outcomes = Counter()
    for identity, row in demand.items():
        request = actor.requests.get(identity)
        outcomes[request.status if request else row["outcome"]] += 1
    assignments = list(actor.assignments.values())
    waits = [
        (a.committed_us - actor.requests[a.request_id].created_us) / 1000 + a.pickup_ms
        for a in assignments
    ]
    committed = len(assignments)
    occupied_us = sum(max(0, min(duration_us, j.end_us) - j.started_us) for j in journeys)
    denominator = duration_us * len(actor.drivers)
    return {
        "demand": len(demand),
        "committed": committed,
        "completed": sum(a.status == "completed" for a in assignments),
        "commit_fraction": committed / len(demand) if demand else None,
        "outcomes": dict(sorted(outcomes.items())),
        "request_to_pickup_ms_conditional": quantiles(waits),
        "pickup_ms_conditional": quantiles([a.pickup_ms for a in assignments]),
        "busy_fraction_in_arrival_window": occupied_us / denominator if denominator else None,
        "busy_includes": "pickup and occupied legs, clipped to the fixed arrival window",
        "wait_denominator": "committed requests only; unmatched demand is retained in outcomes",
    }
