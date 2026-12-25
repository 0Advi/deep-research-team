"""Settings, read from the environment or a .env file."""

from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_MODELS = {
    "demo": "rules",
    "anthropic": "claude-opus-5-6",
    "openai": "gpt-6.2-sol",
    "ollama": "qwen3:4b",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_ignore_empty=True, extra="ignore")

    llm_provider: Literal["demo", "anthropic", "openai", "ollama"] = "demo"
    llm_model: str | None = None
    research_model: str | None = None  # a cheaper model for the researchers
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    embed_model: str | None = None  # "ollama:NAME" or "openai:NAME"
    tavily_api_key: str | None = None

    max_questions: int = 4  # sub-questions in a plan, so parallel researchers
    max_rounds: int = 2  # research rounds, counting the first
    max_steps: int = 5  # model turns each researcher may spend on tools
    min_pages: int = 3  # read in full by each researcher; the app opens those the model didn't
    max_tokens: int = 1_000_000  # a run pauses after this many; 0 means no limit
    max_findings: int = 6  # kept from each researcher
    data_dir: Path = Path("data")

    bind_host: str = "127.0.0.1"  # the address to listen on; the default is this computer only
    allowed_hosts: str = ""  # extra names the app answers to, separated by commas

    @property
    def local_only(self) -> bool:
        return self.bind_host in ("127.0.0.1", "localhost", "::1")

    @property
    def model(self) -> str:
        return self.llm_model or DEFAULT_MODELS[self.llm_provider]

    @property
    def page_bytes(self) -> int:
        """How much of a page a researcher sees. Local models have small context windows."""
        return 3_000 if self.llm_provider == "ollama" else 15_000

    @property
    def check_batch(self) -> int:
        """Statements per fact-checking call. Small models lose their way in long lists."""
        return 3 if self.llm_provider == "ollama" else 8

    @property
    def concurrency(self) -> int:
        return 1 if self.llm_provider == "ollama" else 5


def load_settings() -> Settings:
    load_dotenv()  # provider SDKs read their own keys from the environment
    settings = Settings()
    # Programs that start this one may do so from any folder.
    settings.data_dir = Path(__file__).parent.parent / settings.data_dir
    return settings
