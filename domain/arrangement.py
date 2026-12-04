"""Rank-arrangement fusions shared by live recommendations and replayable trials.

Both arrangements consume the exact same three frozen rank routes (repair wording,
physical clearance, witnessed fitting history).  Only the fusion changes, so a
comparison isolates the arrangement instead of the inputs.
"""
from collections import defaultdict

LEGACY = "RRF-12"
TRIAL_CANDIDATE = "BORDA-V1"
CODES = (LEGACY, TRIAL_CANDIDATE)


def fuse(signals, arrangement):
    """Return kit -> fused score for every kit appearing in at least one route."""
    if arrangement == LEGACY:
        points = defaultdict(float)
        for placements in signals.values():
            for code, position in placements.items():
                points[code] += 1 / (12 + position)
        return dict(points)
    if arrangement == TRIAL_CANDIDATE:
        # A route contributes (length - position); absent kits contribute zero.
        lengths = {name: len(placements) for name, placements in signals.items()}
        points = defaultdict(int)
        for name, placements in signals.items():
            for code, position in placements.items():
                points[code] += lengths[name] - position
        return dict(points)
    raise ValueError(f"Unknown ranking arrangement {arrangement!r}")


def order(signals, arrangement):
    """Fuse the frozen routes and return codes with the stored score, tie-broken by code."""
    points = fuse(signals, arrangement)
    return sorted(points, key=lambda code: (-points[code], code)), points


def score_field(arrangement):
    return "rrf" if arrangement == LEGACY else "borda"
