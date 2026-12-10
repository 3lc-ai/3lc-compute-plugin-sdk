# Copyright 2026 3LC Inc.
# SPDX-License-Identifier: Apache-2.0
"""HTTP value parsing shared by provider transports."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime


def retry_after_seconds(value: str | None, *, now: datetime | None = None) -> float | None:
    """Read Retry-After delay seconds or an HTTP date; malformed values have no delay.

    Header selection and provider-specific millisecond headers belong to the transport.
    Past dates are clamped to zero; negative numeric delays are malformed.
    """
    if not value or not value.strip():
        return None
    try:
        seconds = float(value)
        if seconds < 0:
            return None
    except ValueError:
        try:
            deadline = parsedate_to_datetime(value)
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=UTC)
            current = now or datetime.now(UTC)
            if current.tzinfo is None:
                current = current.replace(tzinfo=UTC)
            seconds = (deadline - current).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    return max(0.0, seconds) if math.isfinite(seconds) else None
