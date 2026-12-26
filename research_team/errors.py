"""Which failures are worth retrying, and how to explain the rest to the user."""

from langgraph.types import RetryPolicy


class ModelOutputError(Exception):
    """The model's reply was unusable. Trying again can work."""


class ModelCutOffError(ModelOutputError):
    """The reply hit the length limit. That takes the longest and would most likely happen again."""


class ModelRefusedError(Exception):
    """The provider's safety system declined. Trying again won't help."""


class ModelSetupError(Exception):
    """A model can't be used as things are. The message tells the user what to do."""


class TokenLimitError(Exception):
    """The run used all the tokens it was allowed."""


# By name, so that no provider's package has to be loaded. Each has classes of its own for these.
NO_CONNECTION = ("ConnectError", "ConnectionError", "APIConnectionError", "TimeoutException")
REFUSED, TOO_LONG = "ModelRefusalError", "ContextOverflowError"


def is_a(error: Exception, *names: str) -> bool:
    return any(kind.__name__ in names for kind in type(error).__mro__)


def is_transient(error: Exception) -> bool:
    if isinstance(error, (ModelRefusedError, ModelCutOffError)) or is_a(error, REFUSED, TOO_LONG):
        return False
    status = getattr(error, "status_code", None)
    if isinstance(status, int) and status > 0:
        return status in (408, 409, 429) or status >= 500
    return isinstance(error, (ModelOutputError, TimeoutError)) or is_a(error, *NO_CONNECTION)


RETRY = RetryPolicy(max_attempts=3, retry_on=is_transient)


def stops_everything(error: Exception) -> bool:
    """True if the next step would fail too: no access, no credit, no connection. After any other
    failure, a run can go on without a step that is optional."""
    if isinstance(error, (ModelOutputError, ModelRefusedError)) or is_a(error, REFUSED):
        return False
    denied = getattr(error, "status_code", None) in (401, 402, 403, 404)
    return denied or is_transient(error) or "credit" in str(error).lower()


def explain(error: Exception) -> str:
    """Turn an error into something the user can act on."""
    status, text = getattr(error, "status_code", None), str(error)
    if isinstance(error, (ModelOutputError, ModelRefusedError, ModelSetupError, TokenLimitError)):
        return text
    if is_a(error, REFUSED):
        return "The model declined this request. Try rewording your question."
    if is_a(error, TOO_LONG):
        return "The text was too long for this model. Choose one that has room for more."
    if status in (401, 403) or "api_key" in text.lower() or "authentication" in text.lower():
        return (
            "The model provider rejected the API key, or none is set. Look under Models, then "
            "continue this run."
        )
    if status == 404:
        return (
            "The provider does not have this model. Look under Models: one for Ollama can be "
            "downloaded there. Otherwise choose another one."
        )
    if status == 429:
        return (
            "The provider's limit is used up for now. Free use often has a limit per day, so "
            "continue this run later, or right away with another model."
        )
    if is_a(error, *NO_CONNECTION):
        return "Could not reach the model. Check your connection, or start Ollama under Models."
    said = text.strip()[:300].rstrip(".") or "Something went wrong"
    return f"{said} ({type(error).__name__})"
