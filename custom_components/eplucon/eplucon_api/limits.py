from collections import deque
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import ceil
from time import monotonic


class ApiAuthError(Exception):
    pass


class ApiError(Exception):
    def __init__(self, message: str, status: int | None = None, retry_after: int | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class InstallationRejected(ApiError):
    pass


def retry_seconds(value: str | None) -> int | None:
    if not value:
        return None
    try:
        if value.isascii() and value.isdigit():
            return max(1, int(value))
        deadline = parsedate_to_datetime(value)
        return max(1, ceil((deadline - datetime.now(timezone.utc)).total_seconds()))
    except (ValueError, OverflowError, TypeError):
        return None


class RequestBudget:
    def __init__(self):
        self.calls: deque[float] = deque()
        self.until: dict[str, float] = {}

    def reserve(self, path: str) -> None:
        now = monotonic()
        while self.calls and self.calls[0] <= now - 60:
            self.calls.popleft()
        for key in ("*", path):
            if (deadline := self.until.get(key, 0)) > now:
                raise ApiError("Portal cooldown", 429 if key == "*" else 503, ceil(deadline - now))
            self.until.pop(key, None)
        # Leave room for other applications sharing this IP.
        if len(self.calls) >= 54:
            raise ApiError("Local request limit", 429, ceil(self.calls[0] + 60 - now))
        self.calls.append(now)

    def defer(self, path: str, status: int, seconds: int) -> None:
        key = "*" if status == 429 else path
        self.until[key] = max(self.until.get(key, 0), monotonic() + seconds)
