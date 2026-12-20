"""Typed failures raised by provider-backed network routing."""

class NetworkRouteProviderError(RuntimeError):
    """A provider failure that must not be mistaken for a successful route."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
