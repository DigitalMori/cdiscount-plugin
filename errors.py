from app.core.exceptions import BusinessRuleViolationError


class CdiscountNotConfiguredError(BusinessRuleViolationError):
    pass


class CdiscountAPIError(Exception):
    def __init__(self, message: str, status_code: int = 0, retry_after: float = 0.0):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


class CdiscountAuthError(CdiscountAPIError):
    """Credentials refused or token unobtainable."""


class CdiscountRateLimitError(CdiscountAPIError):
    """Still throttled after the retries."""
