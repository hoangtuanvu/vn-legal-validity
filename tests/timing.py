"""Wall-clock limits of the timing tests.

A slow shared CI runner sets ``VN_LEGAL_VALIDITY_TIME_SCALE`` (the GitLab test jobs: 4, where these tests took 1.5-2.3 s
against limits of 1.0-2.0 s). Only the absolute limits scale; a check that a time grows linearly with its input never
does, so a quadratic regression still fails everywhere.
"""

from __future__ import annotations

import os


def limit(seconds: float) -> float:
    """``seconds`` times the runner's scale: 1 unless ``VN_LEGAL_VALIDITY_TIME_SCALE`` says more (never less than 1)."""
    try:
        scale = float(os.environ.get("VN_LEGAL_VALIDITY_TIME_SCALE", "1"))
    except ValueError:
        scale = 1.0
    return seconds * max(scale, 1.0)
