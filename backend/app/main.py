import asyncio
import os
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from .agent.orchestrator import InferencePolicy
from .api.routes import router
from .api.security import LocalOnlyMiddleware
from .application.errors import ApplicationError
from .application.projects import ProjectService
from .llm.base import LLMProvider
from .llm.factory import build_provider, load_provider_configs
from .persistence.database import Database
from .persistence.repository import Repository

ProviderFactory = Callable[[str, InferencePolicy], LLMProvider]


def _configured_provider(provider_id: str, policy: InferencePolicy) -> LLMProvider:
    config = next((c for c in load_provider_configs(os.environ) if c.provider == provider_id), None)
    if config is None:
        raise ValueError("Requested provider is not configured on this server.")
    return build_provider(config, policy, os.environ)


def create_app(
    data_dir: Path | None = None,
    provider_factory: ProviderFactory | None = None,
) -> FastAPI:
    root = (data_dir or Path(os.environ.get(
        "DRAFTFORGE_DATA_DIR", Path.home() / ".local" / "share" / "draftforge",
    ))).resolve()
    database = Database(root / "draftforge.sqlite3")
    repository = Repository(database)
    projects = ProjectService(repository, root / "artifacts")
    tasks: set[asyncio.Task] = set()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        database.initialize()
        repository.recover_interrupted_runs()
        projects.reconcile_artifacts()
        try:
            yield
        finally:
            pending = list(tasks)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            repository.recover_interrupted_runs()
            projects.reconcile_artifacts()
            database.dispose()

    app = FastAPI(title="DraftForge local API", version="0.1.0", lifespan=lifespan)
    app.state.database = database
    app.state.repository = repository
    app.state.projects = projects
    app.state.provider_factory = provider_factory or _configured_provider
    app.state.tasks = tasks
    app.include_router(router, prefix="/api")
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
        allow_credentials=False,
    )
    app.add_middleware(LocalOnlyMiddleware)

    @app.exception_handler(ApplicationError)
    async def application_error(_request: Request, exc: ApplicationError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message, "details": exc.details},
        )

    @app.exception_handler(RequestValidationError)
    async def request_validation_error(_request: Request, exc: RequestValidationError):
        details = [{
            "location": [str(part) for part in error["loc"]],
            "code": error["type"],
            "message": error["msg"],
        } for error in exc.errors()]
        return JSONResponse(
            status_code=422,
            content={
                "code": "invalid_request",
                "message": "Request validation failed.",
                "details": details,
            },
        )

    @app.exception_handler(SQLAlchemyError)
    async def storage_error(_request: Request, _exc: SQLAlchemyError):
        return JSONResponse(
            status_code=503,
            content={
                "code": "storage_error",
                "message": "The local database operation failed.",
                "details": [],
            },
        )

    return app


app = create_app()
