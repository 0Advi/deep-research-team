"""Settings, read from the environment or a .env file."""

import json
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

HERE = Path(__file__).parent.parent
# In a copy of the project everything stays in its folder. An installed one has none to write into.
HOME = HERE if (HERE / "pyproject.toml").exists() else Path.home() / ".research-team"
LOCAL_MODEL = "qwen3:4b"  # what this app was tuned with
CATALOG = json.loads((Path(__file__).parent / "catalog.json").read_text())  # see models.py


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_ignore_empty=True, extra="ignore")

    # Until a model is chosen in the app. The providers are those in catalog.json.
    llm_provider: str = "demo"
    llm_model: str | None = None
    research_model: str | None = None  # a cheaper model for the researchers
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    embed_model: str | None = None  # "ollama:NAME" or "openai:NAME"
    tavily_api_key: str | None = None

    max_questions: int = 4  # sub-questions in a plan, so parallel researchers
    max_rounds: int = 2  # research rounds, counting the first
    max_steps: int = 5  # model turns each researcher may spend on tools
    min_pages: int = 3  # if a researcher's model opens fewer, the app opens some itself
    max_tokens: int = 1_000_000  # a run pauses after this many; 0 means no limit
    max_findings: int = 6  # kept from each researcher
    data_dir: Path = Path("data")

    bind_host: str = "127.0.0.1"  # the address to listen on; the default is this computer only
    allowed_hosts: str = ""  # extra names the app answers to, separated by commas

    @property
    def local_only(self) -> bool:
        return self.bind_host in ("127.0.0.1", "localhost", "::1")

    def at_depth(self, depth: str) -> "Settings":
        """The same, with the limits for a quick look or for more thorough research than usual."""
        if depth == "quick":  # one researcher takes the question as it is (graph.py)
            more = {"max_findings": max(8, self.max_findings)}  # nobody else brings any
            return self.model_copy(update={"max_questions": 1, "max_rounds": 1, **more})
        if depth == "thorough":
            more = {
                "max_questions": min(8, max(4, 2 * self.max_questions)),
                "max_rounds": self.max_rounds + 1,
                "max_steps": self.max_steps + 2,
            }
            return self.model_copy(update=more)
        return self

    @property
    def model(self) -> str:
        known = {p["id"]: p.get("models") or [LOCAL_MODEL] for p in CATALOG["providers"]}
        return self.llm_model or known.get(self.llm_provider, [""])[0]


def load_settings() -> Settings:
    # Provider SDKs read their own keys from the environment.
    load_dotenv() if HOME is HERE else load_dotenv(HOME / ".env")
    settings = Settings()
    # Programs that start this one may do so from any folder.
    settings.data_dir = HOME / settings.data_dir
    return settings
