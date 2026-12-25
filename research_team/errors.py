"""Which failures are worth retrying, and how to explain the rest to the user."""

from langgraph.types import RetryPolicy


class ModelOutputError(Exception):
    """The model's reply was unusable. Trying again can work."""


class ModelCutOffError(ModelOutputError):
    """The reply hit the length limit. That takes the longest and would most likely happen again."""


class ModelRefusedError(Exception):
    """The provider's safety system declined. Trying again won't help."""


class TokenLimitError(Exception):
    """The run used all the tokens it was allowed."""


CONNECTION_ERRORS = ("ConnectError", "ConnectionError", "APIConnectionError", "APITimeoutError")


def is_transient(error: Exception) -> bool:
    if isinstance(error, (ModelRefusedError, ModelCutOffError)):
        return False
    status = getattr(error, "status_code", None)
    if isinstance(status, int) and status > 0:
        return status in (408, 409, 429) or status >= 500
    return (
        isinstance(error, (ModelOutputError, ConnectionError, TimeoutError))
        or type(error).__name__ in CONNECTION_ERRORS
    )


RETRY = RetryPolicy(max_attempts=3, retry_on=is_transient)


def stops_everything(error: Exception) -> bool:
    """True if the next step would fail too: no access, no credit, no connection. After any other
    failure, a run can go on without a step that is optional."""
    if isinstance(error, (ModelOutputError, ModelRefusedError)):
        return False
    denied = getattr(error, "status_code", None) in (401, 402, 403, 404)
    return denied or is_transient(error) or "credit" in str(error).lower()


def explain(error: Exception) -> str:
    """Turn an error into something the user can act on."""
    status, text = getattr(error, "status_code", None), str(error)
    if isinstance(error, (ModelOutputError, ModelRefusedError, TokenLimitError)):
        return text
    if status in (401, 403) or "api_key" in text.lower() or "authentication" in text.lower():
        return (
            "The model provider rejected the API key, or none is set. Check your .env file, "
            "restart the server, then continue this run."
        )
    if status == 404:
        return (
            "The provider does not have this model. Check LLM_MODEL in your .env file. "
            "With Ollama, download the model first."
        )
    if status == 429:
        return "The provider's rate limit or credit limit was reached. Continue this run later."
    if type(error).__name__ in CONNECTION_ERRORS:
        return "Could not reach the model provider. Check your connection, or start Ollama."
    return f"{type(error).__name__}: {text[:300]}"
