"""Daily Briefing curation pipeline package."""


class BriefingError(RuntimeError):
    """Base structured failure carrying Agent-Ready recovery metadata."""

    def __init__(self, code: str, message: str, fix: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.fix = fix


class BriefingConfigError(BriefingError):
    """Raised when runtime config, proxy, path, or CLI arguments are invalid."""


class BriefingLeaseConflict(BriefingError):
    """Raised when another non-expired briefing run currently holds the lease."""

    def __init__(self, run_id: int, lease_expires_at: str) -> None:
        msg = f"active briefing run {run_id} holds lease until {lease_expires_at}"
        super().__init__("briefing_lease_conflict", msg, "Wait for active run or wait until lease expires.")
        self.run_id = run_id
        self.lease_expires_at = lease_expires_at


class BriefingEmptyPoolError(BriefingError):
    """Raised when neither public nor interest RSS pool yields eligible items."""


class BriefingBudgetError(BriefingError):
    """Raised when DeepSeek API key is missing or daily briefing cap is reached."""
