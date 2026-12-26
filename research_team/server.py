"""HTTP API and web page."""

import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

import aiosqlite
from fastapi import Depends, FastAPI, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.store.sqlite.aio import AsyncSqliteStore
from pydantic import BaseModel, Field, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .a2a import router as a2a_routes
from .auth import COOKIE, LOCAL, MIN_PASSWORD, SESSION_SECONDS, Auth, RequireSession
from .choices import Choice, Look
from .config import Settings, load_settings
from .errors import ModelSetupError, explain
from .graph import build_graph
from .library import Library, build_embedder
from .models import Models
from .models_api import router as model_routes
from .report import report_markdown, report_page, report_sources
from .researcher import Deps, title_of
from .runs import END_STATES, Conflict, RunManager
from .shelf import Shelf
from .trace import Traces
from .web import FetchError

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"
MAX_UPLOAD = 20_000_000
# The page may only load the app's own files. Reports quote the open web, so if a script ever got
# into one, the browser would refuse to run it.
PAGE_POLICY = (
    "default-src 'self'; img-src 'self' data:; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]


class CheckedFiles(StaticFiles):
    """Files that a browser may keep but has to ask about before it uses them again. Otherwise an
    update could mix old modules with new ones."""

    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


def attachment(title: str, ending: str) -> dict[str, str]:
    """The header that makes a browser save a file under this title."""
    name = " ".join(re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", title).split())[:80].strip(" .")
    # A browser that doesn't know the second form takes the first.
    value = f'attachment; filename="report.{ending}"; '
    value += f"filename*=UTF-8''{quote(name or 'report')}.{ending}"
    return {"Content-Disposition": value}


class Password(BaseModel):
    password: str = Field(min_length=1, max_length=200)


class NewKey(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class NewRun(BaseModel):
    question: Text
    auto_approve: bool = False
    model: str = Field(default="", max_length=300)  # for the whole team; "" is the usual one
    follows: str = ""  # id of a finished run this question follows up on
    depth: Literal["quick", "normal", "thorough"] = "normal"
    look: Look = Look()
    choose_evidence: bool = False  # pause before the report is written
    settle_disagreements: bool = False  # research and judge contradictions; costs more


class Often(BaseModel):
    days: Literal[0, 1, 7, 30]  # 0: not any more


class Preferences(BaseModel):
    awake: bool  # keep a Mac from falling asleep while the team works


class Page(BaseModel):
    address: str = Field(min_length=4, max_length=2000)


class FollowUp(BaseModel):
    question: Text
    about: str = Field(default="", max_length=600)  # the passage of the report that it is about


class Words(BaseModel):
    words: str = Field(max_length=200)


class PlanDecision(BaseModel):
    action: Literal["approve", "revise"]
    questions: list[Text] | None = Field(default=None, min_length=1, max_length=8)
    feedback: str = Field(default="", max_length=1000)


class EvidenceDecision(BaseModel):
    # A finding's id, or a source's URL for all its findings, and what to do with it.
    choices: dict[str, Choice] = Field(default={}, max_length=500)
    # Research these first, then pause again.
    questions: list[Text] = Field(default=[], max_length=8)


class NewVersion(BaseModel):
    # Every question of the new version, or null for the same ones. Only those that the run has not
    # researched yet get a researcher.
    plan: list[Text] | None = Field(default=None, min_length=1, max_length=50)
    choices: dict[str, Choice] = Field(default={}, max_length=500)
    choose_evidence: bool = False
    settle_disagreements: bool = False
    model: str = Field(default="", max_length=300)  # as in NewRun


class Continuation(BaseModel):
    model: str = Field(default="", max_length=300)  # "" goes on with the one it had


def create_app(settings: Settings | None = None, deps: Deps | None = None) -> FastAPI:
    config = settings or load_settings()
    auth = Auth(config.data_dir)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        usual = f"{config.llm_provider}:{config.model}"
        models = Models(config, {usual: deps.llm} if deps else None)
        library = Library(config.data_dir / "library.db", build_embedder(models.meaning))
        shelf = Shelf(config.data_dir / "shelf.db")
        app.state.models = models
        app.state.deps = deps or Deps(config, None, library, shelf=shelf)
        async with (
            AsyncSqliteSaver.from_conn_string(str(config.data_dir / "checkpoints.db")) as saver,
            AsyncSqliteStore.from_conn_string(str(config.data_dir / "memory.db")) as store,
            aiosqlite.connect(config.data_dir / "runs.db") as db,
        ):
            await store.setup()
            graph = build_graph(saver, store)
            traces = Traces(config.data_dir / "traces.db")
            manager = RunManager(graph, app.state.deps, db, saver, store, models, traces)
            manager.awake.wanted = models.saved.get("awake", True)
            await manager.start()
            app.state.manager = manager
            try:
                yield
            finally:
                await manager.close()

    app = FastAPI(title="Research team", lifespan=lifespan)
    app.add_middleware(RequireSession, auth=auth)
    # Only answer to known names. That stops other websites from reaching the app by pointing
    # their own domain name at this machine.
    extra = [h.strip() for h in config.allowed_hosts.split(",") if h.strip()]
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[*LOCAL, *extra])

    def runs(request: Request) -> RunManager:
        return request.app.state.manager

    def existing_run(run_id: str, request: Request) -> str:
        if run_id not in runs(request).runs:
            raise HTTPException(404, "This run does not exist.")
        return run_id

    Runs = Annotated[RunManager, Depends(runs)]
    RunId = Annotated[str, Depends(existing_run)]

    @app.exception_handler(Conflict)
    async def conflict(_: Request, error: Conflict):
        return Response(
            json.dumps({"detail": str(error)}), status_code=409, media_type="application/json"
        )

    @app.exception_handler(ModelSetupError)
    async def not_set_up(_: Request, error: ModelSetupError):
        return Response(
            json.dumps({"detail": str(error)}), status_code=422, media_type="application/json"
        )

    def signed_in(request: Request) -> Response:
        response = Response(status_code=204)
        response.set_cookie(
            COOKIE,
            auth.open_session(),
            max_age=SESSION_SECONDS,
            httponly=True,
            samesite="strict",
            secure=request.url.hostname not in LOCAL,  # anywhere else it needs HTTPS
        )
        return response

    @app.get("/api/session")
    async def session(request: Request):
        ready = auth.has_password()
        return {
            "signed_in": auth.valid_session(request.cookies.get(COOKIE)),
            "has_password": ready,
            "can_set_up": not ready and config.local_only,
        }

    @app.post("/api/setup", status_code=204)
    async def set_up(body: Password, request: Request):
        """Choose the first password. Only on this computer: online, a stranger could be first."""
        if not config.local_only:
            raise HTTPException(403, "Set the password on the server itself.")
        if len(body.password) < MIN_PASSWORD:
            raise HTTPException(422, f"Use at least {MIN_PASSWORD} characters.")
        if auth.has_password() or not await asyncio.to_thread(auth.set_password, body.password):
            raise HTTPException(409, "A password is already set. Sign in with it.")
        return signed_in(request)

    @app.post("/api/session", status_code=204)
    async def sign_in(body: Password, request: Request):
        address = request.client.host if request.client else ""
        if not auth.allow_attempt(address):
            raise HTTPException(429, "Too many attempts. Wait a minute, then try again.")
        async with auth.hashing:
            correct = await asyncio.to_thread(auth.check_password, body.password)
        if not correct:
            raise HTTPException(401, "That password is not right.")
        auth.attempts.pop(address, None)
        return signed_in(request)

    @app.delete("/api/session", status_code=204)
    async def sign_out(request: Request):
        auth.close_session(request.cookies.get(COOKIE))
        response = Response(status_code=204)
        response.delete_cookie(COOKIE)
        return response

    app.include_router(model_routes)
    app.include_router(a2a_routes)

    @app.get("/api/keys")
    async def list_keys():
        """The keys for other programs, by name. The keys themselves are not kept."""
        return auth.keys()

    @app.post("/api/keys", status_code=201)
    async def make_key(body: NewKey):
        try:
            return {"key": auth.add_key(body.name)}
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    @app.delete("/api/keys/{key_id}", status_code=204)
    async def take_back_key(key_id: int):
        auth.drop_key(key_id)

    @app.get("/api/runs")
    async def list_runs(manager: Runs):
        return manager.overview()

    @app.post("/api/runs", status_code=201)
    async def create_run(body: NewRun, manager: Runs):
        if body.follows and body.follows not in manager.runs:
            raise HTTPException(404, "The run you are following up on does not exist.")
        try:
            chosen = body.model_dump() | {"look": body.look.chosen()}
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return await manager.create(**chosen)

    @app.post("/api/runs/{run_id}/ask")
    async def ask(run_id: RunId, body: FollowUp, manager: Runs):
        try:
            return await manager.ask(run_id, body.question, " ".join(body.about.split()))
        except (Conflict, ModelSetupError):
            raise
        except Exception as error:
            log.exception("Follow-up on %s failed", run_id)
            raise HTTPException(502, explain(error)) from error

    @app.post("/api/runs/{run_id}/plan", status_code=202)
    async def decide_plan(run_id: RunId, body: PlanDecision, manager: Runs):
        if body.action == "revise" and not body.feedback.strip():
            raise HTTPException(422, "Say what to change in the plan.")
        manager.answer(run_id, body.model_dump())

    @app.post("/api/runs/{run_id}/evidence", status_code=202)
    async def choose_evidence(run_id: RunId, body: EvidenceDecision, manager: Runs):
        try:
            manager.choose_evidence(run_id, body.choices, body.questions)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.post("/api/runs/{run_id}/branch", status_code=201)
    async def branch_run(run_id: RunId, body: NewVersion, manager: Runs):
        try:
            return await manager.branch(run_id, **body.model_dump())
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.post("/api/runs/{run_id}/resume", status_code=202)
    async def resume_run(run_id: RunId, manager: Runs, body: Continuation | None = None):
        await manager.resume(run_id, body.model if body else "")

    @app.post("/api/runs/{run_id}/start", status_code=202)
    async def start_now(run_id: RunId, manager: Runs):
        """Don't wait in line."""
        await manager.start_now(run_id)

    @app.post("/api/runs/{run_id}/again", status_code=201)
    async def again(run_id: RunId, manager: Runs):
        """Research the same question anew, and tell what changed."""
        return await manager.again(run_id)

    @app.put("/api/runs/{run_id}/again", status_code=204)
    async def look_again(run_id: RunId, body: Often, manager: Runs):
        await manager.look_again(run_id, body.days)

    @app.get("/api/settings")
    async def read_settings(manager: Runs):
        shelf = manager.deps.shelf
        return {
            "awake": manager.awake.wanted,
            "can_stay_awake": manager.awake.possible,
            "shelf": await asyncio.to_thread(shelf.size) if shelf else None,
        }

    @app.delete("/api/shelf", status_code=204)
    async def empty_shelf(manager: Runs):
        """Throw away the pages that were kept. Reports and their quotes stay."""
        if manager.deps.shelf:
            await asyncio.to_thread(manager.deps.shelf.empty)

    @app.post("/api/search")
    async def search(body: Words, manager: Runs, request: Request):
        """Where words stand in reports, quotes, answers and documents. They are not part of the
        address, because addresses end up in logs."""
        library = request.app.state.deps.library
        return {
            "runs": manager.find(body.words),
            "documents": await asyncio.to_thread(library.find, body.words),
        }

    @app.get("/api/runs/{run_id}/pages")
    async def list_pages(run_id: RunId, manager: Runs):
        """The numbers of the sources whose text can be read here."""
        return sorted(await manager.pages(run_id))

    @app.get("/api/runs/{run_id}/pages/{n}")
    async def read_source(run_id: RunId, n: int, manager: Runs):
        """The page behind a source of a report, as the team has read it."""
        if page := (await manager.pages(run_id)).get(n):
            return page
        raise HTTPException(404, "This page was not kept. Open it on the web.")

    @app.get("/api/runs/{run_id}/trace")
    async def read_trace(run_id: RunId, manager: Runs):
        """Every step of the team, every call of a model, every search and page, with its time."""
        return await manager.trace(run_id)

    @app.get("/api/runs/{run_id}/trace/{span}")
    async def read_step(run_id: RunId, span: str, manager: Runs):
        """The words that went to a model and came back."""
        if words := await manager.trace_words(run_id, span):
            return words
        raise HTTPException(404, "Nothing was recorded for this step.")

    @app.put("/api/settings", status_code=204)
    async def change_settings(body: Preferences, manager: Runs):
        manager.models.save(awake=body.awake)
        manager.awake.update(wanted=body.awake)

    @app.post("/api/runs/{run_id}/hurry", status_code=202)
    async def write_now(run_id: RunId, manager: Runs):
        await manager.hurry(run_id)

    @app.post("/api/runs/{run_id}/recheck")
    async def recheck(run_id: RunId, manager: Runs):
        return await manager.recheck(run_id)

    @app.post("/api/runs/{run_id}/stop", status_code=202)
    async def stop_run(run_id: RunId, manager: Runs):
        await manager.stop(run_id)

    @app.delete("/api/runs/{run_id}", status_code=204)
    async def delete_run(run_id: RunId, manager: Runs):
        await manager.delete(run_id)

    @app.get("/api/runs/{run_id}/events")
    async def events(run_id: RunId, manager: Runs, last_event_id: Annotated[int, Header()] = 0):
        async def stream():
            async for seq, event in manager.follow(run_id, last_event_id):
                prefix = f"id: {seq}\n" if seq else ""
                yield f"{prefix}data: {json.dumps(event)}\n\n"
            if manager.runs.get(run_id, {}).get("status") in END_STATES:
                yield "event: end\ndata: {}\n\n"

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
        )

    @app.get("/api/runs/{run_id}/report.{ending}")
    async def download(run_id: RunId, ending: Literal["md", "html", "bib"], manager: Runs):
        """The report as Markdown, as a web page that shows its quotes, or only its sources for a
        reference manager."""
        make, kind = {
            "md": (report_markdown, "text/markdown"),
            "html": (report_page, "text/html"),
            "bib": (report_sources, "application/x-bibtex"),
        }[ending]
        run = manager.runs[run_id]
        text = make(run["question"], manager.events[run_id])
        if text is None:
            raise HTTPException(404, "This run has no report yet.")
        return Response(text, media_type=kind, headers=attachment(run["question"], ending))

    @app.get("/api/documents")
    def list_documents(request: Request):
        return request.app.state.deps.library.all()

    @app.post("/api/documents", status_code=201)
    async def add_document(file: UploadFile, request: Request):
        data = await file.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "Files can be up to 20 MB.")
        name = Path(file.filename or "document").name
        try:
            return await asyncio.to_thread(request.app.state.deps.library.add, name, data)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e

    @app.post("/api/documents/page", status_code=201)
    async def add_page(body: Page, request: Request):
        """Read a page of the web now, and keep its text with the documents."""
        deps = request.app.state.deps
        link = body.address if "://" in body.address else f"https://{body.address}"
        try:
            text = await deps.fetch(link)
            name = title_of(text) or link
            return await asyncio.to_thread(deps.library.add, name, text.encode(), link)
        except (FetchError, ValueError) as e:
            raise HTTPException(422, f"{e}".rstrip(".") + ".") from e

    @app.delete("/api/documents/{doc_id}", status_code=204)
    def delete_document(doc_id: str, request: Request):
        request.app.state.deps.library.delete(doc_id)

    @app.get("/")
    async def page():
        headers = {"Cache-Control": "no-cache", "Content-Security-Policy": PAGE_POLICY}
        return FileResponse(STATIC / "index.html", headers=headers)

    app.mount("/static", CheckedFiles(directory=STATIC), name="static")
    return app
