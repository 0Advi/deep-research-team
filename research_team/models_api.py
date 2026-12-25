"""The part of the HTTP API that is about models: choosing, downloading, connecting, trying out."""

import asyncio
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .errors import ModelSetupError, explain
from .library import build_embedder
from .models import Models
from .trial import try_out

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/models")


def models(request: Request) -> Models:
    return request.app.state.models


Known = Annotated[Models, Depends(models)]


class Chosen(BaseModel):
    team: str = Field(max_length=300)  # as in models.py, such as "ollama:qwen3:4b"
    researchers: str = Field(default="", max_length=300)  # "" if they work with the same one


class Named(BaseModel):
    name: str = Field(min_length=1, max_length=300)


class Access(BaseModel):
    key: str = Field(default="", max_length=1000)
    address: str = Field(default="", max_length=500)


@router.get("")
async def overview(known: Known, request: Request):
    everything = await known.overview()
    library = request.app.state.deps.library
    return everything | {
        "meaning": known.meaning,
        "times": request.app.state.manager.times(),
        "documents": len(await asyncio.to_thread(library.all)),
    }


@router.put("", status_code=204)
async def choose(body: Chosen, known: Known):
    known.choose(body.team, body.researchers)


@router.put("/meaning", status_code=204)
async def search_by_meaning(body: Chosen, known: Known, request: Request):
    """Choose the model that finds passages by meaning, or none."""
    embedder = build_embedder(body.team)
    if embedder:
        try:
            await asyncio.wait_for(asyncio.to_thread(embedder.embed_query, "heat pumps"), 60)
        except Exception as error:
            log.warning("The embedding model failed", exc_info=True)
            raise HTTPException(502, explain(error)) from error
    known.save(meaning=body.team)
    request.app.state.deps.library.use(embedder)


class Sharing(BaseModel):
    share: bool


@router.put("/documents", status_code=204)
async def share_documents(body: Sharing, known: Known):
    """Whether passages from the owner's documents may go to models of a provider."""
    known.save(share_documents=body.share)


@router.post("/trial")
async def trial(body: Named, known: Known):
    """Have a model do one small task, and remember how it did."""
    try:
        result = await try_out(await known.llm(body.name))
    except ModelSetupError:
        raise
    except Exception as error:
        log.warning("Trying out %s failed", body.name, exc_info=True)
        raise HTTPException(502, explain(error)) from error
    known.save(trials=known.trials | {body.name: result})
    return result


@router.post("/ollama", status_code=204)
async def start_ollama(known: Known):
    await known.start_ollama()


@router.post("/downloads", status_code=202)
async def download(body: Named, known: Known):
    await known.download(body.name)


@router.delete("/downloads", status_code=204)
async def cancel_download(name: str, known: Known):
    await known.cancel(name)


@router.delete("/local", status_code=204)
async def remove(name: str, known: Known):
    await known.remove(name)


def existing(provider: str, known: Known) -> str:
    if provider not in known.providers:
        raise HTTPException(404, "The app does not know this provider.")
    return provider


Provider = Annotated[str, Depends(existing)]


@router.get("/providers/{provider}")
async def offered(provider: Provider, known: Known):
    """The names of all its models."""
    return await known.offered(provider)


@router.put("/providers/{provider}", status_code=204)
async def connect(provider: Provider, body: Access, known: Known):
    await known.connect(provider, body.key, body.address)


@router.delete("/providers/{provider}", status_code=204)
async def disconnect(provider: Provider, known: Known):
    known.disconnect(provider)


@router.post("/providers/{provider}/models", status_code=204)
async def add(provider: Provider, body: Named, known: Known):
    """Put one more of its models among those to choose from."""
    known.add(provider, body.name)
