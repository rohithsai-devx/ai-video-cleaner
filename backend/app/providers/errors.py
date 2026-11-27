"""Errors from a model call. The node retry policy reads ``retryable``."""


class ProviderError(Exception):
    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


class TransportError(ProviderError):
    """The request got no usable answer: a timeout, a connection error, a 429 or a 5xx.

    Always retryable, and ``retry.retry_transport`` already waited it out with backoff before it
    reaches a caller. ``retry_after`` is the provider's Retry-After in seconds, when it sent one.
    """

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message, retryable=True)
        self.retry_after = retry_after


class InvalidResponse(ProviderError):
    def __init__(self, feedback: str, content: str = "") -> None:
        super().__init__(f"Invalid model response: {feedback}", retryable=True)
        self.feedback = feedback
        self.content = content


class NodeRetriesExhausted(ProviderError):
    def __init__(self, node: str, attempts: int, last_error: ProviderError) -> None:
        super().__init__(
            f"{node} failed after {attempts} calls: {last_error}", retryable=last_error.retryable
        )
        self.last_error = last_error
