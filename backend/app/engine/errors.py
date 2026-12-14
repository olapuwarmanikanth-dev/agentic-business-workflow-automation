"""Error classes that decide what the engine does next."""

from __future__ import annotations


class StepError(Exception):
    kind = "permanent"


class TransientError(StepError):
    """Timeouts, provider unavailable, connector hiccups: retried with backoff."""

    kind = "transient"


class PermanentError(StepError):
    """Schema violations, permission denied, invalid arguments: the run fails immediately."""

    kind = "permanent"
