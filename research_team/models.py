"""Which models the team can work with, where they run, and which one is chosen.

`catalog.json` lists the providers that the app knows and the local models that suit it. What the
owner chooses on the page is saved in the data folder and comes before .env. So do the keys: each is
only ever sent to its own provider, and the page learns no more than whether there is one.

A model is written as "provider:name", such as "ollama:qwen3:4b".
"""

import asyncio
import ipaddress
import json
import logging
import os
import re
import shutil
import subprocess
from copy import copy
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import ollama

from .config import CATALOG, Settings
from .errors import ModelSetupError
from .llm import LLM, Model, build_llm
from .researcher import Deps

log = logging.getLogger(__name__)
LOCAL, OWN = (
    "ollama",
    "own",
)  # providers without a key page: this computer, and a server of one's own
MODEL_NAME = re.compile(r"[\w.-]+(/[\w.-]+)*(:[\w.-]+)?")
MAC_APP = Path("/Applications/Ollama.app")
NEEDED = {"tools", "structured_outputs"}  # what a model has to support, as OpenRouter calls it


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    about: str  # what it costs, and what happens to the texts it gets
    address: str = ""  # of its API, if that is like OpenAI's
    key_page: str = ""  # where to make a key
    variable: str = ""  # where .env may have one
    check: str = ""  # what to ask for to see if a key works, if its list of models needs none
    models: tuple[str, ...] = ()  # good ones for this work, the best first
    free: bool = False  # it can be used for a while without paying
    parallel: int = 4  # as in Model
    small: bool = False
    effort: str = ""


@dataclass
class Download:
    name: str
    done: int = 0  # bytes
    total: int = 0
    error: str = ""
    task: asyncio.Task | None = field(default=None, repr=False)


def memory() -> int | None:
    """This computer's memory in bytes, if the system tells."""
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, ValueError, OSError):
        return None


def fit(size: int, room: int | None) -> str:
    """Whether a local model of this size leaves the computer enough memory for everything else."""
    if not room:
        return ""
    share = (1.1 * size + 1.2e9) / room  # with the text that it works on
    return "good" if share < 0.5 else "tight" if share < 0.75 else "too big"


def in_cloud(name: str) -> bool:
    """Whether Ollama passes a model's work on to its own computers."""
    return name.endswith(("-cloud", ":cloud"))


def older(version: str, needed: str) -> bool:
    numbers = lambda text: [int(n) for n in re.findall(r"\d+", text)[:3]]  # noqa: E731
    return numbers(version) < numbers(needed)


def full_name(name: str) -> str:
    """The name under which Ollama lists a model."""
    return name if ":" in name.rpartition("/")[2] else f"{name}:latest"


def near(address: str) -> bool:
    """Whether this is an address on the owner's own computers, and not on the internet."""
    host = urlsplit(address).hostname or ""
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        return host == "localhost" or host.endswith((".local", ".localhost", ".internal"))


def checked_address(address: str) -> str:
    """The address of an API as it is used. Raises ModelSetupError if the key and the texts would
    cross the internet in the open."""
    address = address.strip().rstrip("/")
    url = urlsplit(address if "://" in address else f"http://{address}")
    host = url.hostname or ""
    if url.scheme not in ("http", "https") or not host:
        raise ModelSetupError("This is not an address. It looks like http://localhost:1234/v1.")
    if url.scheme == "http" and not near(url.geturl()):
        raise ModelSetupError("Use an address with https. With http, others could read along.")
    return url.geturl().rstrip("/")


class Models:
    """What is chosen, and everything needed to use it."""

    def __init__(self, settings: Settings, built: dict[str, LLM] | None = None):
        """`built` are models that are there already, by how they are written."""
        self.settings, self.path = settings, settings.data_dir / "models.json"
        self.saved = self._load()
        self.providers = {p["id"]: Provider(**p) for p in CATALOG["providers"]}
        self.built: dict = dict(built or {})
        self.able: dict[str, list[str]] = {}  # name in Ollama -> what that model can do
        self.downloads: dict[str, Download] = {}

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text())
        except FileNotFoundError:
            return {}
        except ValueError:  # the app has to start all the same, and nothing is thrown away
            log.exception("%s is damaged, so the settings in .env count", self.path)
            self.path.replace(self.path.with_suffix(".damaged"))
            return {}

    # ---------- What is chosen ----------

    @property
    def team(self) -> str:
        return self.saved.get("team") or f"{self.settings.llm_provider}:{self.settings.model}"

    @property
    def researchers(self) -> str:
        """The researchers' own model, or nothing if they work with the same one."""
        if self.saved.get("team"):
            return self.saved.get("researchers", "")
        name = self.settings.research_model
        return f"{self.settings.llm_provider}:{name}" if name else ""

    @property
    def meaning(self) -> str:
        """The model that finds passages in documents by what they mean, or nothing."""
        return self.saved.get("meaning", self.settings.embed_model or "")

    def choose(self, team: str, researchers: str = "") -> None:
        for ref in (team, researchers):
            if ref:
                self.find(ref)
        self.save(team=team, researchers="" if researchers == team else researchers)

    def save(self, **changes) -> None:
        self.saved |= changes
        new = self.path.with_suffix(".new")
        # It may hold keys, so nobody else on this computer may read it.
        with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
            json.dump(self.saved, file, indent=1)
        new.replace(self.path)

    def key(self, provider: str) -> str:
        known = self.providers[provider].variable
        return self.saved.get("keys", {}).get(provider) or os.environ.get(known, "")

    def ready(self, provider: str) -> bool:
        """Whether its models can be used. For Ollama, that takes asking it."""
        if provider == OWN:
            return bool(self.saved.get("address"))
        return not self.providers[provider].key_page or bool(self.key(provider))

    # ---------- Using a model ----------

    def find(self, ref: str) -> Model:
        """The model that is written like this. Raises ModelSetupError if something is missing."""
        id_, _, name = ref.partition(":")
        name, provider = name.strip(), self.providers.get(id_)
        if not provider or not name:
            raise ModelSetupError(f"The app does not know the model {ref}. Choose another one.")
        if not self.ready(id_):
            raise ModelSetupError(f"{provider.name} is not set up. Add it under Models first.")
        model = Model(id_, name, provider.address, self.key(id_), provider.small, provider.parallel)
        if id_ == LOCAL and not in_cloud(name):
            known = next((m for m in CATALOG["local"] if m["name"] == name), {})
            options = tuple(known.get("options", {}).items())
            ponders = known.get("think", True)
            return replace(
                model, home=True, small=True, parallel=1, ponders=ponders, options=options
            )
        if id_ == OWN:
            home, address = near(self.saved["address"]), self.saved["address"]
            return replace(model, home=home, small=home, parallel=1 if home else 4, address=address)
        effort = self.settings.llm_effort if id_ == "anthropic" else provider.effort
        return replace(model, home=id_ == "demo", effort=effort)

    async def llm(self, ref: str) -> LLM:
        if ref in self.built:
            return self.built[ref]
        model = self.find(ref)
        if model.provider == LOCAL:
            model = replace(model, thinks="thinking" in await self.abilities(model.name))
        if model not in self.built:
            self.built[model] = build_llm(model)
        return self.built[model]

    async def equip(self, deps: Deps, team: str = "", researchers: str | None = None) -> Deps:
        """The same as `deps`, with these models or else the chosen ones."""
        if researchers is None:
            researchers = "" if team else self.researchers
        deps, team = copy(deps), team or self.team
        deps.llm = await self.llm(team)
        deps.research_llm = await self.llm(researchers) if researchers else None
        deps.documents = self.may_see_documents(team, researchers)
        return deps

    def may_see_documents(self, *refs: str) -> bool:
        """Whether passages from the owner's documents may go to all of these models. They stay on
        the owner's own computers unless the owner has said otherwise."""
        at_home = all(ref in self.built or self.find(ref).home for ref in refs if ref)
        return at_home or self.saved.get("share_documents", False)

    # ---------- Ollama ----------

    def client(self, seconds: float | None = 5) -> ollama.AsyncClient:
        return ollama.AsyncClient(timeout=seconds)

    async def abilities(self, name: str) -> list[str]:
        """What a model in Ollama can do, such as "tools" and "thinking"."""
        if name not in self.able:
            self.able[name] = (await self.client(15).show(name)).capabilities or []
        return self.able[name]

    async def local(self) -> dict:
        """The models that are in Ollama, or whether it could be started."""

        async def can(name: str) -> list[str]:
            try:
                return await self.abilities(name)
            except Exception:  # one damaged model must not hide the others
                log.warning("Ollama tells nothing about %s", name, exc_info=True)
                return []

        try:
            listed = (await self.client().list()).models
            version = await self.version()
        except (ConnectionError, httpx.HTTPError, ollama.ResponseError):
            return {"running": False, "installed": bool(start_command()), "models": []}
        able = await asyncio.gather(*(can(m.model) for m in listed))
        room, models = memory(), []
        for model, can in zip(listed, able, strict=True):
            cloud = in_cloud(model.model)
            models.append(
                {
                    "id": f"{LOCAL}:{model.model}",
                    "name": model.model,
                    "size": 0 if cloud else model.size,
                    "fit": "" if cloud else fit(model.size, room),
                    "cloud": cloud,
                    # Researchers search with tools, and Ollama's own computers fill in no forms.
                    "usable": "tools" in can and not cloud,
                    "embeds": "embedding" in can,
                }
            )
        update = update_command()
        more = {"version": version, "update": update}
        return {"running": True, "installed": True, "models": models, **more}

    async def version(self) -> str:
        # The package has no function for this.
        reply = await self.client()._client.get("/api/version")
        return reply.json().get("version", "") if reply.is_success else ""

    async def download(self, name: str) -> None:
        """Have Ollama fetch a model. It goes on in the background."""
        name = name.strip().removeprefix("ollama pull ").removeprefix("ollama run ").strip()
        if not MODEL_NAME.fullmatch(name):
            raise ModelSetupError("This is not the name of a model. It looks like qwen3:4b.")
        name = full_name(name)
        known = {full_name(m["name"]): m for m in CATALOG["local"] + CATALOG["embedders"]}
        needed = known.get(name, {}).get("needs", "")
        if needed and older(version := await self.version(), needed):
            text = (
                f"{name} needs Ollama {needed} or newer, and you have {version}. Update it first."
            )
            raise ModelSetupError(text)
        old = self.downloads.get(name)
        if not old or old.error:
            item = self.downloads[name] = Download(name)
            item.task = asyncio.create_task(self._pull(item))

    async def _pull(self, item: Download) -> None:
        parts: dict[str, tuple[int, int]] = {}
        try:
            async for step in await self.client(None).pull(item.name, stream=True):
                if step.digest and step.total:
                    parts[step.digest] = (step.completed or 0, step.total)
                    item.done, item.total = map(sum, zip(*parts.values(), strict=True))
        except (ConnectionError, httpx.HTTPError):
            item.error = "The connection to Ollama broke off. Try again: it goes on from there."
        except ollama.ResponseError as error:
            missing = "does not exist" in str(error) or error.status_code == 404
            item.error = f"Ollama says: {error}"[:300]
            if missing:
                item.error = "Ollama has no model with this name. Look it up on ollama.com."
        else:
            self.able.pop(item.name, None)
            del self.downloads[item.name]

    async def cancel(self, name: str) -> None:
        """Stop a download, or forget one that failed. Ollama keeps what it has for another time."""
        if item := self.downloads.pop(name, None):
            item.task.cancel()
            await asyncio.gather(item.task, return_exceptions=True)

    async def remove(self, name: str) -> None:
        if f"{LOCAL}:{name}" in (self.team, self.researchers):
            raise ModelSetupError("The team works with this model. Choose another one first.")
        try:
            await self.client(60).delete(name)
        except ollama.ResponseError as error:
            if error.status_code != 404:  # otherwise it is gone already
                raise ModelSetupError(f"Ollama says: {error}"[:300]) from error
        except (ConnectionError, httpx.HTTPError) as error:
            raise ModelSetupError("Ollama is not answering. Start it, then try again.") from error
        self.able.pop(name, None)
        self.save(trials={k: v for k, v in self.trials.items() if k != f"{LOCAL}:{name}"})

    async def start_ollama(self) -> None:
        command = start_command()
        if not command:
            raise ModelSetupError("Ollama is not on this computer. Get it from ollama.com.")
        quiet = subprocess.DEVNULL
        # It is a program of its own, and goes on when this one ends.
        subprocess.Popen(command, stdout=quiet, stderr=quiet, start_new_session=True)  # noqa: ASYNC220
        for _ in range(40):
            await asyncio.sleep(0.25)
            if (await self.local())["running"]:
                return
        raise ModelSetupError("Ollama did not start. Open it yourself, then try again.")

    # ---------- Providers ----------

    async def offered(self, provider: str, key: str | None = None, address: str = "") -> list[str]:
        """The names of a provider's models. Asking for them is free, and shows if the key works.
        Without a `key`, the saved one is used."""
        known = self.providers[provider]
        address = address or known.address or self.saved.get("address", "")
        key = self.key(provider) if key is None else key
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        if provider == "openai":
            address = "https://api.openai.com/v1"
        if provider == "anthropic":
            address = "https://api.anthropic.com/v1"
            headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        try:
            async with self.http() as client:
                if known.check:
                    reply = await client.get(f"{address}{known.check}", headers=headers)
                    if reply.status_code in (401, 403):
                        raise ModelSetupError(f"{known.name} did not accept this key.")
                reply = await client.get(
                    f"{address}/models",
                    params={"limit": 1000} if provider == "anthropic" else None,
                    headers=headers,
                )
        except httpx.HTTPError as error:
            raise ModelSetupError(f"{known.name} is not answering at {address}.") from error
        if reply.status_code in (400, 401, 403):
            raise ModelSetupError(f"{known.name} did not accept this key.")
        try:
            names = [
                str(m["id"]).removeprefix("models/")
                for m in reply.json()["data"]
                # OpenRouter tells what each of its models can do.
                if NEEDED <= set(m.get("supported_parameters", NEEDED))
            ]
        except (ValueError, KeyError, TypeError):
            names = []
        if reply.is_error or not names:
            text = f"There is no list of models at {address}. The address may need /v1 at its end."
            raise ModelSetupError(text)
        return sorted(names, key=str.lower)

    def http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=20)

    async def connect(self, provider: str, key: str = "", address: str = "") -> None:
        """Save a key, or the address of one's own server, if it works."""
        key, keys = "".join(key.split()), dict(self.saved.get("keys", {}))
        if provider == OWN:
            address = checked_address(address)
            if address != self.saved.get("address"):
                keys.pop(OWN, None)  # it belongs to another server
        elif not key:
            raise ModelSetupError("Paste the key first.")
        if key:
            keys[provider] = key
        names = await self.offered(provider, keys.get(provider, ""), address)
        changes: dict = {"keys": keys}
        if provider == OWN:
            changes |= {"address": address, "added": self.added | {OWN: names[:20]}}
        self.save(**changes)

    def disconnect(self, provider: str) -> None:
        used = [ref for ref in (self.team, self.researchers) if ref.startswith(f"{provider}:")]
        if used:
            raise ModelSetupError("The team works with it. Choose another model first.")
        keys = {k: v for k, v in self.saved.get("keys", {}).items() if k != provider}
        self.save(keys=keys, **({"address": ""} if provider == OWN else {}))

    @property
    def added(self) -> dict[str, list[str]]:
        """Further models that the owner wants to choose from, by provider."""
        return self.saved.get("added", {})

    @property
    def trials(self) -> dict[str, dict]:
        """What trying out a model has shown, by how it is written (trial.py)."""
        return self.saved.get("trials", {})

    def add(self, provider: str, name: str) -> None:
        self.find(f"{provider}:{name}")
        names = self.added.get(provider, [])
        self.save(added=self.added | {provider: [*names, *({name} - set(names))]})

    # ---------- For the page ----------

    async def overview(self) -> dict:
        room = memory()
        local = await self.local()
        here = {m["name"] for m in local["models"]}

        def missing(models: list[dict]) -> list[dict]:
            version = local.get("version", "")
            return [
                m
                | {"name": full_name(m["name"]), "fit": fit(m["size"], room)}
                | {"outdated": bool(version) and older(version, m.get("needs", "0"))}
                for m in models
                if full_name(m["name"]) not in here
            ]

        return {
            "team": self.team,
            "researchers": self.researchers,
            "memory": room,
            "local": local,
            "suggested": missing(CATALOG["local"]),
            "embedders": missing(CATALOG["embedders"]),
            "downloads": [
                {"name": d.name, "done": d.done, "total": d.total, "error": d.error}
                for d in self.downloads.values()
            ],
            "providers": [self._shown(p) for p in self.providers.values() if p.id != LOCAL],
            "share_documents": self.saved.get("share_documents", False),
            "home": self._at_home([m["id"] for m in local["models"]]),
            "trials": self.trials,
        }

    def _at_home(self, local: list[str]) -> list[str]:
        """The models that no text leaves the owner's computers for."""
        own = [f"{OWN}:{name}" for name in self.added.get(OWN, [])] if self.ready(OWN) else []
        refs = dict.fromkeys([*local, *own, "demo:rules", self.team])
        return [ref for ref in refs if self.usable(ref) and self.find(ref).home]

    def usable(self, ref: str) -> bool:
        try:
            return bool(self.find(ref))
        except ModelSetupError:
            return False

    def _shown(self, provider: Provider) -> dict:
        names = [*provider.models, *self.added.get(provider.id, [])]
        return {
            "id": provider.id,
            "name": provider.name,
            "about": provider.about,
            "free": provider.free,
            "key_page": provider.key_page,
            "ready": self.ready(provider.id),
            "saved": provider.id in self.saved.get("keys", {}) or provider.id == OWN,
            "address": self.saved.get("address", "") if provider.id == OWN else "",
            "models": [{"id": f"{provider.id}:{n}", "name": n} for n in dict.fromkeys(names)],
        }


def update_command() -> str:
    """How to update Ollama if Homebrew has installed it. The program for Macs updates itself."""
    program = shutil.which("ollama")
    return "brew upgrade ollama" if program and "Cellar" in os.path.realpath(program) else ""


def start_command() -> list[str]:
    """How to start Ollama on this computer, or nothing."""
    if os.environ.get("OLLAMA_HOST"):
        return []  # it may be another computer's
    if MAC_APP.exists():
        return ["open", "-a", str(MAC_APP)]
    program = shutil.which("ollama")
    return [program, "serve"] if program else []
