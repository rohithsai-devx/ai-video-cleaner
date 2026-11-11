"""Errors from a model call. The node retry policy reads ``retryable``."""


class ProviderError(Exception):
    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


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
