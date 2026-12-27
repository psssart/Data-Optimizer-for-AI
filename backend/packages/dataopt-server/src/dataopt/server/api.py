"""Local HTTP API used by the desktop UI.

Security model (the server only ever listens on loopback):

* every ``/api/v1`` route except ``/health`` requires ``Authorization: Bearer <token>``;
  the token is generated per launch and only known to the process that started us;
* the ``Host`` header must be a loopback name, which blocks DNS-rebinding attacks;
* CORS is limited to the desktop app's webview origins, so arbitrary websites
  cannot read responses.
"""

# No `from __future__ import annotations`: FastAPI must resolve the dependency
# annotations of the routes defined inside create_app() at runtime.

import secrets
import threading
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Any, Literal

import anyio
from fastapi import APIRouter, Depends, FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, TypeAdapter
from starlette.middleware.trustedhost import TrustedHostMiddleware

from dataopt.core.ai import (
    TASKS,
    AIResult,
    AIRun,
    AIRunConflict,
    AIRunManager,
    AIRunNotFound,
    ProviderError,
    ProviderStatus,
    TaskInfo,
    configured_task,
    export_ai_result,
    open_provider,
    provider_statuses,
    read_ai_result,
)
from dataopt.core.engines import (
    EngineInstallRun,
    EngineManager,
    EngineStatus,
    InstallAction,
    InstallRunConflict,
    InstallRunManager,
    InstallRunNotFound,
    InstallRunState,
    UnknownEngineError,
)
from dataopt.core.engines.defaults import adopt_as_default_engine, forget_engine
from dataopt.core.engines.installer import EngineInstaller, InstallError
from dataopt.core.engines.registry import engine_home
from dataopt.core.epub_preview import BookSection
from dataopt.core.formats import FORMATS, FormatInfo, inspect_document
from dataopt.core.html_preview import PagePreview
from dataopt.core.inspection import InspectionResult
from dataopt.core.jobs import (
    Job,
    JobConflict,
    JobDetail,
    JobNotFound,
    JobQueue,
    JobStats,
    JobStore,
    JobStreamEvent,
    SubscriptionClosed,
    default_database_path,
)
from dataopt.core.manifest import Manifest, UnknownEntriesError
from dataopt.core.pipeline import JobOptions
from dataopt.core.qa import QualityReport
from dataopt.core.quality_report import (
    FolderQualityReport,
    export_report,
    folder_quality,
    render_markdown,
)
from dataopt.core.results import (
    IMAGE_TYPES,
    ResultDetail,
    ResultError,
    ResultSummary,
    check_result,
    list_results,
    load_result,
    result_asset,
    result_dir,
    source_document,
    source_page,
    source_section,
    source_sections,
    source_sheets,
    stored_report,
)
from dataopt.core.scanner import ScanConfigError, ScanOptions, scan_directory
from dataopt.core.settings import (
    Settings,
    SettingsError,
    default_data_dir,
    load_settings,
    save_settings,
)
from dataopt.core.token_report import (
    FolderTokenReport,
    file_tokens,
    folder_tokens,
    report_tokens,
)
from dataopt.core.tokens import (
    TokenCounts,
    TokenizerError,
    TokenizerManager,
    TokenizerStatus,
)
from dataopt.core.xlsx_inspection import SheetGrid

API_VERSION = "v1"
API_PREFIX = f"/api/{API_VERSION}"

DEFAULT_ALLOWED_ORIGINS = (
    "tauri://localhost",  # Tauri on macOS / Linux
    "http://tauri.localhost",  # Tauri on Windows
    "https://tauri.localhost",
    "http://localhost:1420",  # Vite dev server
)
DEFAULT_ALLOWED_HOSTS = ("127.0.0.1", "localhost", "[::1]")


def package_version() -> str:
    return version("dataopt-server")


@dataclass(frozen=True)
class ServerConfig:
    token: str
    settings_path: Path | None = None
    """``None`` means the default location in the user config directory."""
    allowed_origins: tuple[str, ...] = DEFAULT_ALLOWED_ORIGINS
    allowed_hosts: tuple[str, ...] = field(default=DEFAULT_ALLOWED_HOSTS)
    data_dir: Path | None = None
    """``None`` means the default data directory (engines, models, job database)."""
    heartbeat_seconds: float = 15.0
    """Comment lines on idle event streams, so dead connections are noticed."""

    def __post_init__(self) -> None:
        if len(self.token) < 32:
            raise ValueError("API token must be at least 32 characters long")


# --- errors ----------------------------------------------------------------------------


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorBody


def _error_response(status: int, code: str, message: str) -> JSONResponse:
    body = ErrorResponse(error=ErrorBody(code=code, message=message))
    return JSONResponse(status_code=status, content=body.model_dump())


# --- request/response models -----------------------------------------------------------


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    version: str
    api_version: str = API_VERSION


class ScanRequest(BaseModel):
    input: Path
    """A folder, scanned recursively, or one document."""
    output: Path
    options: ScanOptions | None = None
    """Overrides the scan options from the settings file for this request."""


class InspectRequest(BaseModel):
    path: Path
    extract_text: bool = False
    password: str | None = None


class JobRequest(BaseModel):
    input: Path
    output: Path
    files: list[str] | None = None
    """Relative paths from the scan of ``input``. ``None`` converts every PDF found."""
    options: JobOptions


class ReportExportRequest(BaseModel):
    output: Path
    """Output folder of a conversion."""
    path: Path
    """Absolute destination, ``.md`` (Markdown) or ``.json``."""
    tokenizer: str | None = None
    """Tokenizer of the token estimates; the one in the settings when omitted."""


class ReportExportResponse(BaseModel):
    path: str


class AIRunRequest(BaseModel):
    output: Path
    file: str
    variant: str | None = None
    """The engine id of a ``Name (engine).md`` result; ``None`` for ``Name.md``."""
    task: str
    provider: str | None = None
    """A configured provider id; the default provider when omitted."""
    min_chars: int = Field(default=200, ge=1, le=100_000)
    """Shorter paragraphs are not sent."""
    check_meaning: bool = False
    """Also ask the provider whether each rewrite kept the meaning (a second request
    per paragraph); a rewrite it finds changed, or cannot judge, is rejected."""


class AIExportRequest(BaseModel):
    output: Path
    file: str
    variant: str | None = None
    task: str
    path: Path
    """Absolute ``.md`` destination chosen by the user."""


def _require_absolute(input_root: Path, output_root: Path) -> None:
    """The server's working directory is arbitrary, so relative paths (and drive-relative
    ones such as ``/`` on Windows) would point somewhere the user never chose."""
    for name, path in (("Input", input_root), ("Output", output_root)):
        if not path.expanduser().is_absolute():
            raise ApiError(
                400, "invalid_directories", f"{name} directory must be an absolute path: {path}"
            )


class EngineRemoval(BaseModel):
    """What deleting an engine would do, asked before the user confirms."""

    engine_id: str
    space_freed: int
    """Roughly the bytes deleting the engine and its models frees."""
    blocked: str | None = None
    """Why it cannot be deleted now (a job or an install uses it)."""


class EngineRemoved(BaseModel):
    engine_id: str
    default_engine: str | None
    """The default engine afterwards."""
    default_changed: bool


# --- services --------------------------------------------------------------------------


class Services:
    """Long-lived objects of one app. The job queue starts on first use."""

    def __init__(self, config: ServerConfig) -> None:
        self.data_dir = config.data_dir or default_data_dir()
        self.settings_path = config.settings_path
        self.engines = EngineManager(self.data_dir)
        self.tokenizers = TokenizerManager(self.data_dir)
        self._lock = threading.Lock()
        self._store: JobStore | None = None
        self._jobs: JobQueue | None = None
        self._ai_runs: AIRunManager | None = None
        self._installs: InstallRunManager | None = None
        self._closed = False

    @property
    def jobs(self) -> JobQueue:
        with self._lock:
            if self._closed:
                raise ApiError(503, "shutting_down", "The application is shutting down.")
            if self._jobs is None:
                self._store = JobStore(default_database_path(self.data_dir))
                self._jobs = JobQueue(self._store, lambda: EngineManager(self.data_dir))
            return self._jobs

    def engines_in_use(self) -> set[str]:
        """Engines of queued and running jobs; without starting the job queue."""
        with self._lock:
            jobs = self._jobs
        return set() if jobs is None else jobs.engines_in_use()

    @property
    def ai_runs(self) -> AIRunManager:
        with self._lock:
            if self._closed:
                raise ApiError(503, "shutting_down", "The application is shutting down.")
            if self._ai_runs is None:
                self._ai_runs = AIRunManager()
            return self._ai_runs

    @property
    def installs(self) -> InstallRunManager:
        with self._lock:
            if self._closed:
                raise ApiError(503, "shutting_down", "The application is shutting down.")
            if self._installs is None:
                self._installs = InstallRunManager(
                    lambda: EngineManager(self.data_dir),
                    on_ready=lambda manager, engine_id: adopt_as_default_engine(
                        manager, engine_id, self.settings_path
                    ),
                )
            return self._installs

    def close(self, timeout: float = 30.0) -> None:
        """Cancel the running job, AI runs and engine installs, and end event streams.
        Safe to call more than once."""
        with self._lock:
            self._closed = True
            jobs, store, ai_runs, installs = self._jobs, self._store, self._ai_runs, self._installs
            self._jobs = self._store = self._ai_runs = self._installs = None
        if installs is not None:
            installs.close(timeout)
        if ai_runs is not None:
            ai_runs.close(timeout)
        if jobs is not None:
            jobs.close(timeout)
        if store is not None:
            store.close()


def services_of(app: FastAPI) -> Services:
    services: Services = app.state.services
    return services


def _sse(event: JobStreamEvent) -> bytes:
    data = TypeAdapter(JobStreamEvent).dump_json(event).decode()
    return f"id: {event.seq}\nevent: {event.type}\ndata: {data}\n\n".encode()


# --- app -------------------------------------------------------------------------------


def create_app(config: ServerConfig) -> FastAPI:
    app = FastAPI(
        title="Data Optimizer for AI",
        version=package_version(),
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=None,
        redoc_url=None,
        responses={
            401: {"model": ErrorResponse},
            400: {"model": ErrorResponse},
            500: {"model": ErrorResponse},
        },
    )
    services = Services(config)
    app.state.services = services
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(config.allowed_hosts))
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(config.allowed_origins),
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.exception_handler(ApiError)
    async def _handle_api_error(_: Request, exc: ApiError) -> JSONResponse:
        return _error_response(exc.status, exc.code, exc.message)

    bearer = HTTPBearer(auto_error=False)

    def require_token(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> None:
        supplied = credentials.credentials if credentials else ""
        if not secrets.compare_digest(supplied.encode(), config.token.encode()):
            raise ApiError(401, "unauthorized", "Missing or invalid API token.")

    def current_settings() -> Settings:
        try:
            return load_settings(config.settings_path)
        except SettingsError as exc:
            raise ApiError(500, "settings_invalid", str(exc)) from exc

    public = APIRouter(prefix=API_PREFIX)
    private = APIRouter(prefix=API_PREFIX, dependencies=[Depends(require_token)])

    @public.get("/health", response_model=HealthResponse, tags=["system"])
    def health() -> HealthResponse:
        return HealthResponse(version=package_version())

    @private.get("/settings", response_model=Settings, tags=["settings"])
    def get_settings(settings: Annotated[Settings, Depends(current_settings)]) -> Settings:
        return settings

    @private.put("/settings", response_model=Settings, tags=["settings"])
    def put_settings(new: Settings) -> Settings:
        save_settings(new, config.settings_path)
        return new

    @private.post("/scan", response_model=Manifest, tags=["files"])
    def scan(
        request: ScanRequest, settings: Annotated[Settings, Depends(current_settings)]
    ) -> Manifest:
        _require_absolute(request.input, request.output)
        try:
            return scan_directory(request.input, request.output, request.options or settings.scan)
        except ScanConfigError as exc:
            raise ApiError(400, "invalid_directories", str(exc)) from exc

    @private.post("/inspect", response_model=InspectionResult, tags=["files"])
    def inspect(
        request: InspectRequest, settings: Annotated[Settings, Depends(current_settings)]
    ) -> InspectionResult:
        if not request.path.is_file():
            raise ApiError(400, "not_a_file", f"Not a file: {request.path}")
        return inspect_document(
            request.path,
            extract_text=request.extract_text,
            min_chars_per_page=settings.inspection.min_chars_per_page,
            password=request.password,
        )

    # --- formats ---

    @private.get("/formats", response_model=list[FormatInfo], tags=["system"])
    def formats() -> list[FormatInfo]:
        """The source formats the application converts. Which engines read each one is in
        ``GET /engines`` (``capabilities.formats``)."""
        return [fmt.info() for fmt in FORMATS.values()]

    # --- engines ---

    @private.get("/engines", response_model=list[EngineStatus], tags=["engines"])
    def engines(include_testing: bool = False, probe: bool = True) -> list[EngineStatus]:
        """Starts each installed engine's worker briefly, in parallel; can take a few seconds.

        With ``probe=false`` it answers at once: installed engines are ``unchecked``, and
        ``/engines/{engine_id}`` checks each one."""
        return services.engines.statuses(include_testing=include_testing, probe=probe)

    install_errors: dict[int | str, dict[str, Any]] = {
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
    }

    @private.get("/engines/installs", response_model=list[EngineInstallRun], tags=["engines"])
    def engine_installs() -> list[EngineInstallRun]:
        """The latest install of each engine started since the application opened."""
        return services.installs.runs()

    @private.get(
        "/engines/{engine_id}",
        response_model=EngineStatus,
        tags=["engines"],
        responses={404: {"model": ErrorResponse}},
    )
    def engine(engine_id: str) -> EngineStatus:
        """One engine's status. Starts its worker briefly when it is installed."""
        try:
            return services.engines.status(engine_id)
        except UnknownEngineError as exc:
            raise ApiError(404, "unknown_engine", str(exc)) from exc

    @private.post(
        "/engines/{engine_id}/install",
        response_model=EngineInstallRun,
        status_code=202,
        tags=["engines"],
        responses=install_errors,
    )
    def install_engine(engine_id: str) -> EngineInstallRun:
        """Start installing the engine into its own Python environment, then download its
        models. Runs in the background: poll ``/engines/installs``."""
        try:
            return services.installs.start(engine_id)
        except UnknownEngineError as exc:
            raise ApiError(404, "unknown_engine", str(exc)) from exc
        except InstallRunConflict as exc:
            raise ApiError(409, "install_running", str(exc)) from exc

    @private.post(
        "/engines/{engine_id}/prepare",
        response_model=EngineInstallRun,
        status_code=202,
        tags=["engines"],
        responses=install_errors,
    )
    def prepare_engine(engine_id: str) -> EngineInstallRun:
        """Start downloading the models of an installed engine. Runs in the background like
        an install, and is cancelled the same way: poll ``/engines/installs``."""
        try:
            return services.installs.start(engine_id, InstallAction.PREPARE)
        except UnknownEngineError as exc:
            raise ApiError(404, "unknown_engine", str(exc)) from exc
        except InstallRunConflict as exc:
            raise ApiError(409, "install_running", str(exc)) from exc

    @private.post(
        "/engines/{engine_id}/update",
        response_model=EngineInstallRun,
        status_code=202,
        tags=["engines"],
        responses=install_errors,
    )
    def update_engine(engine_id: str) -> EngineInstallRun:
        """Start installing a managed engine again for this application version, with the
        settings it was installed with (an ``outdated`` engine needs this). Runs in the
        background like an install: poll ``/engines/installs``."""
        try:
            return services.installs.start(engine_id, InstallAction.UPDATE)
        except UnknownEngineError as exc:
            raise ApiError(404, "unknown_engine", str(exc)) from exc
        except InstallRunConflict as exc:
            raise ApiError(409, "install_running", str(exc)) from exc

    @private.post(
        "/engines/{engine_id}/install/cancel",
        response_model=EngineInstallRun,
        tags=["engines"],
        responses=install_errors,
    )
    def cancel_engine_install(engine_id: str) -> EngineInstallRun:
        """Ask a running install or model download to stop; the previous environment, if
        any, is kept."""
        try:
            return services.installs.cancel(engine_id)
        except InstallRunNotFound as exc:
            raise ApiError(404, "install_not_found", str(exc)) from exc

    def removal_blocker(engine_id: str) -> str | None:
        name = services.engines.spec(engine_id).name
        running = {
            run.engine_id
            for run in services.installs.runs()
            if run.state is InstallRunState.RUNNING
        }
        if engine_id in running:
            return f"{name} is being installed. Wait for it to finish, or cancel it."
        if engine_id in services.engines_in_use():
            return f"A queued or running job uses {name}. Wait for it to finish, or cancel it."
        return None

    def removable_home(engine_id: str) -> None:
        try:
            spec = services.engines.spec(engine_id)
        except UnknownEngineError as exc:
            raise ApiError(404, "unknown_engine", str(exc)) from exc
        if not engine_home(services.data_dir, engine_id).is_dir():
            raise ApiError(
                409, "not_installed", f"{spec.name} is not installed by the application."
            )

    @private.get(
        "/engines/{engine_id}/removal",
        response_model=EngineRemoval,
        tags=["engines"],
        responses=install_errors,
    )
    def engine_removal(engine_id: str) -> EngineRemoval:
        """How much space deleting the engine frees, and whether it can be deleted now.
        Walks the install and uv's cache: can take a few seconds."""
        removable_home(engine_id)
        installer = EngineInstaller(services.engines)
        return EngineRemoval(
            engine_id=engine_id,
            space_freed=installer.space_freed(engine_id),
            blocked=removal_blocker(engine_id),
        )

    @private.delete(
        "/engines/{engine_id}",
        response_model=EngineRemoved,
        tags=["engines"],
        responses=install_errors,
    )
    def delete_engine(engine_id: str) -> EngineRemoved:
        """Delete the engine's environment and models, and the uv cache entries no other
        engine uses. Refused while a job or an install uses the engine. If it was the
        default engine, the first other installed engine becomes the default."""
        removable_home(engine_id)
        try:
            with services.installs.removing(engine_id):
                blocked = removal_blocker(engine_id)
                if blocked:
                    raise ApiError(409, "engine_busy", blocked)
                # Not measured again: the dialog has asked /removal, and walking a large
                # install would hold up the delete for seconds.
                EngineInstaller(services.engines).uninstall(engine_id)
        except InstallRunConflict as exc:
            raise ApiError(409, "engine_busy", str(exc)) from exc
        except InstallError as exc:  # InstallLocked: the CLI is installing it
            raise ApiError(409, "engine_busy", str(exc)) from exc
        except OSError as exc:
            raise ApiError(500, "delete_failed", f"Could not delete {engine_id}: {exc}") from exc
        changed = forget_engine(services.engines, engine_id, services.settings_path)
        return EngineRemoved(
            engine_id=engine_id,
            default_engine=load_settings(services.settings_path).conversion.engine,
            default_changed=changed,
        )

    # --- tokenizers ---

    tokenizer_errors: dict[int | str, dict[str, Any]] = {
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
    }

    @private.get("/tokenizers", response_model=list[TokenizerStatus], tags=["tokens"])
    def tokenizers() -> list[TokenizerStatus]:
        """Tokenizers for token estimates and whether each is downloaded."""
        return services.tokenizers.statuses()

    @private.post(
        "/tokenizers/{tokenizer_id}/download",
        response_model=TokenizerStatus,
        tags=["tokens"],
        responses=tokenizer_errors,
    )
    def download_tokenizer(tokenizer_id: str) -> TokenizerStatus:
        """Download a tokenizer's vocabulary (a few MB) and verify its pinned SHA-256."""
        try:
            return services.tokenizers.download(tokenizer_id)
        except TokenizerError as exc:
            raise _tokenizer_error(exc) from exc

    @private.delete(
        "/tokenizers/{tokenizer_id}",
        status_code=204,
        tags=["tokens"],
        responses=tokenizer_errors,
    )
    def remove_tokenizer(tokenizer_id: str) -> None:
        """Delete a downloaded vocabulary. Nothing happens when there is none."""
        try:
            services.tokenizers.remove(tokenizer_id)
        except TokenizerError as exc:
            raise _tokenizer_error(exc) from exc

    def tokens_for_report(
        output: Path, settings: Settings, tokenizer: str | None
    ) -> FolderTokenReport:
        return report_tokens(
            services.data_dir, output, services.tokenizers, tokenizer or settings.tokens.tokenizer
        )

    # --- jobs (fixed paths before /jobs/{job_id}) ---

    @private.post("/jobs", response_model=Job, status_code=201, tags=["jobs"])
    def submit_job(
        request: JobRequest, settings: Annotated[Settings, Depends(current_settings)]
    ) -> Job:
        options = request.options
        for engine_id in [options.engine, *options.fallback_engines]:
            try:
                services.engines.spec(engine_id)
            except UnknownEngineError as exc:
                raise ApiError(400, "unknown_engine", str(exc)) from exc
        if "min_chars_per_page" not in options.model_fields_set:
            options = options.model_copy(
                update={"min_chars_per_page": settings.inspection.min_chars_per_page}
            )
        if "tokenizer" not in options.model_fields_set:
            options = options.model_copy(update={"tokenizer": settings.tokens.tokenizer})
        _require_absolute(request.input, request.output)
        try:
            manifest = scan_directory(request.input, request.output, settings.scan)
            entries = manifest.select(request.files)
        except ScanConfigError as exc:
            raise ApiError(400, "invalid_directories", str(exc)) from exc
        except UnknownEntriesError as exc:
            raise ApiError(400, "unknown_files", str(exc)) from exc
        if not entries:
            raise ApiError(400, "no_files", f"No PDF files to convert in {manifest.input_root}.")
        try:
            return services.jobs.submit(manifest, entries, options)
        except JobConflict as exc:
            raise ApiError(503, "shutting_down", str(exc)) from exc

    @private.get("/jobs", response_model=list[Job], tags=["jobs"])
    def list_jobs(limit: Annotated[int, Query(ge=1, le=1000)] = 100) -> list[Job]:
        """Newest first, with live progress for active jobs."""
        return services.jobs.recent(limit)

    @private.get("/jobs/stats", response_model=JobStats, tags=["jobs"])
    def job_stats() -> JobStats:
        return services.jobs.stats()

    @private.get(
        "/jobs/events",
        tags=["jobs"],
        response_class=StreamingResponse,
        responses={
            200: {
                "description": "Server-sent events. ``data`` is a JobStreamEvent; the first "
                "is a snapshot. Apply the rest in order (``seq`` increases by one; a new "
                "snapshot replaces all state).",
                "content": {
                    "text/event-stream": {"schema": {"$ref": "#/components/schemas/JobStreamEvent"}}
                },
            }
        },
    )
    def job_events() -> StreamingResponse:
        subscription = services.jobs.subscribe()

        async def stream() -> AsyncIterator[bytes]:
            try:
                # Padding first: some web views (WebKit) hold back the first bytes of a
                # response to sniff its type, which would delay the snapshot.
                yield b":" + b" " * 2048 + b"\n\n"
                idle_since = time.monotonic()
                while True:
                    # Short waits keep cancellation (client gone) prompt.
                    event = await anyio.to_thread.run_sync(subscription.get, 1.0)
                    if event is not None:
                        idle_since = time.monotonic()
                        yield _sse(event)
                    elif time.monotonic() - idle_since >= config.heartbeat_seconds:
                        idle_since = time.monotonic()
                        yield b": ping\n\n"
            except SubscriptionClosed:
                return
            finally:
                subscription.close()

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @private.get(
        "/jobs/{job_id}",
        response_model=JobDetail,
        tags=["jobs"],
        responses={404: {"model": ErrorResponse}},
    )
    def get_job(job_id: str) -> JobDetail:
        job = services.jobs.get(job_id)
        if job is None:
            raise _job_not_found(job_id)
        return job

    @private.post(
        "/jobs/{job_id}/cancel",
        response_model=Job,
        tags=["jobs"],
        responses={404: {"model": ErrorResponse}},
    )
    def cancel_job(job_id: str) -> Job:
        """Queued jobs stop at once; a running job stops after the current engine call."""
        try:
            return services.jobs.cancel(job_id)
        except JobNotFound as exc:
            raise _job_not_found(job_id) from exc

    @private.delete(
        "/jobs/{job_id}",
        status_code=204,
        tags=["jobs"],
        responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
    )
    def delete_job(job_id: str) -> None:
        """Remove a finished job from the history. Output files and reports are kept."""
        try:
            services.jobs.delete(job_id)
        except JobNotFound as exc:
            raise _job_not_found(job_id) from exc
        except JobConflict as exc:
            raise ApiError(409, "job_active", str(exc)) from exc

    # --- results (read back from an output folder) ---

    OutputParam = Annotated[Path, Query(description="Output folder of a conversion.")]
    FileParam = Annotated[
        str, Query(min_length=1, description="Source PDF relative to the input folder (POSIX).")
    ]
    VariantParam = Annotated[
        str | None,
        Query(
            description="Engine id of a ``Name (engine).md`` result, a conversion kept next "
            "to another engine's; omitted for ``Name.md``."
        ),
    ]
    result_errors: dict[int | str, dict[str, Any]] = {
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    }

    @private.get(
        "/results", response_model=list[ResultSummary], tags=["results"], responses=result_errors
    )
    def results(output: OutputParam) -> list[ResultSummary]:
        """Every converted file in an output folder (read from its workspace in the app data)."""
        try:
            return list_results(services.data_dir, output)
        except ResultError as exc:
            raise _result_error(exc) from exc

    @private.get(
        "/results/file", response_model=ResultDetail, tags=["results"], responses=result_errors
    )
    def result(output: OutputParam, file: FileParam, variant: VariantParam = None) -> ResultDetail:
        """Raw Markdown split by source page, provenance, warnings, source state."""
        try:
            return load_result(services.data_dir, output, file, variant)
        except ResultError as exc:
            raise _result_error(exc) from exc

    @private.post(
        "/results/quality",
        response_model=QualityReport,
        tags=["results"],
        responses=result_errors,
    )
    def recheck_result(
        output: OutputParam, file: FileParam, variant: VariantParam = None
    ) -> QualityReport:
        """Run the quality checks again on a converted file and store the new report.

        Checks read only the stored raw output: no engine runs and the PDF is not opened.
        """
        try:
            return check_result(services.data_dir, output, file, variant)
        except ResultError as exc:
            raise _result_error(exc) from exc

    @private.get(
        "/results/quality",
        response_model=QualityReport,
        tags=["results"],
        responses=result_errors,
    )
    def result_quality(
        output: OutputParam, file: FileParam, variant: VariantParam = None
    ) -> QualityReport:
        """The stored quality report of a converted file (404 ``not_checked`` when none)."""
        try:
            return stored_report(services.data_dir, output, file, variant)
        except ResultError as exc:
            raise _result_error(exc) from exc

    @private.get(
        "/results/report",
        response_model=FolderQualityReport,
        tags=["results"],
        responses=result_errors,
    )
    def quality_report(output: OutputParam) -> FolderQualityReport:
        """Every converted file's quality status, with totals per check. Checks nothing."""
        try:
            return folder_quality(services.data_dir, output)
        except ResultError as exc:
            raise _result_error(exc) from exc

    TokenizerParam = Annotated[
        str | None,
        Query(description="Tokenizer id; the one in the settings when omitted."),
    ]

    @private.get(
        "/results/report/markdown",
        tags=["results"],
        response_class=PlainTextResponse,
        responses={
            **result_errors,
            200: {"content": {"text/markdown": {"schema": {"type": "string"}}}},
        },
    )
    def quality_report_markdown(
        output: OutputParam,
        settings: Annotated[Settings, Depends(current_settings)],
        tokenizer: TokenizerParam = None,
    ) -> PlainTextResponse:
        """The folder's quality report as Markdown, with every stored finding and token
        estimates (with ``tokenizer``, else the settings' one; the approximation when that
        cannot be loaded)."""
        try:
            tokens = tokens_for_report(output, settings, tokenizer)
            text = render_markdown(services.data_dir, output, tokens)
        except ResultError as exc:
            raise _result_error(exc) from exc
        return PlainTextResponse(text, media_type="text/markdown; charset=utf-8")

    @private.post(
        "/results/report/export",
        response_model=ReportExportResponse,
        tags=["results"],
        responses={400: {"model": ErrorResponse}, **result_errors},
    )
    def export_quality_report(
        request: ReportExportRequest, settings: Annotated[Settings, Depends(current_settings)]
    ) -> ReportExportResponse:
        """Write the folder's quality report to a file the user chose (``.md`` or ``.json``),
        with token estimates."""
        try:
            tokens = tokens_for_report(request.output, settings, request.tokenizer)
            path = export_report(services.data_dir, request.output, request.path, tokens)
        except ResultError as exc:
            raise _result_error(exc) from exc
        return ReportExportResponse(path=str(path))

    token_errors = {**result_errors, 409: {"model": ErrorResponse}}

    @private.get(
        "/results/tokens",
        response_model=FolderTokenReport,
        tags=["results", "tokens"],
        responses=token_errors,
    )
    def result_tokens(
        output: OutputParam,
        settings: Annotated[Settings, Depends(current_settings)],
        tokenizer: TokenizerParam = None,
    ) -> FolderTokenReport:
        """Estimated tokens of every converted file and their totals (not API usage).

        Counts are cached next to each raw output and made again when its texts change.
        """
        try:
            return folder_tokens(
                services.data_dir,
                output,
                services.tokenizers,
                tokenizer or settings.tokens.tokenizer,
            )
        except TokenizerError as exc:
            raise _tokenizer_error(exc) from exc
        except ResultError as exc:
            raise _result_error(exc) from exc

    @private.get(
        "/results/file/tokens",
        response_model=TokenCounts,
        tags=["results", "tokens"],
        responses=token_errors,
    )
    def result_file_tokens(
        output: OutputParam,
        file: FileParam,
        settings: Annotated[Settings, Depends(current_settings)],
        tokenizer: TokenizerParam = None,
        variant: VariantParam = None,
    ) -> TokenCounts:
        """Estimated tokens of one converted file (not API usage)."""
        try:
            return file_tokens(
                services.data_dir,
                output,
                file,
                services.tokenizers,
                tokenizer or settings.tokens.tokenizer,
                variant,
            )
        except TokenizerError as exc:
            raise _tokenizer_error(exc) from exc
        except ResultError as exc:
            raise _result_error(exc) from exc

    @private.get("/ai/tasks", response_model=list[TaskInfo], tags=["ai"])
    def ai_tasks() -> list[TaskInfo]:
        """AI-assisted optimization tasks."""
        return [task.info() for task in TASKS.values()]

    @private.get("/ai/providers", response_model=list[ProviderStatus], tags=["ai"])
    def ai_providers(
        settings: Annotated[Settings, Depends(current_settings)],
    ) -> list[ProviderStatus]:
        """Configured language-model providers and whether each can be used.

        Nothing is sent to check: remote servers need ``allow_remote``, and a provider
        that names an API key variable needs it set. Keys are never returned.
        """
        return provider_statuses(settings.ai)

    @private.get(
        "/results/file/ai",
        response_model=AIResult,
        tags=["results", "ai"],
        responses=result_errors,
    )
    def result_file_ai(
        output: OutputParam,
        file: FileParam,
        task: str,
        settings: Annotated[Settings, Depends(current_settings)],
        variant: VariantParam = None,
    ) -> AIResult:
        """The stored result of an AI task on one converted file (never exported)."""
        if task not in TASKS:
            raise ApiError(404, "unknown_task", f"Unknown AI task: {task}")
        try:
            raw_dir = result_dir(services.data_dir, output, file, variant)
        except ResultError as exc:
            raise _result_error(exc) from exc
        found = read_ai_result(raw_dir, configured_task(task, settings.ai.prompts))
        if found is None:
            raise ApiError(404, "no_ai_result", f"No {task} result for {file}.")
        return found

    ai_run_errors: dict[int | str, dict[str, Any]] = {
        **result_errors,
        409: {"model": ErrorResponse},
    }

    @private.post("/ai/runs", response_model=AIRun, tags=["ai"], responses=ai_run_errors)
    def start_ai_run(
        request: AIRunRequest, settings: Annotated[Settings, Depends(current_settings)]
    ) -> AIRun:
        """Start an AI task on one converted file in the background (one run at a time).

        The provider is checked before anything is queued; the text is sent paragraph by
        paragraph while the run goes. Poll ``/ai/runs/{run_id}``; the result is then at
        ``/results/file/ai``.
        """
        if request.task not in TASKS:
            raise ApiError(404, "unknown_task", f"Unknown AI task: {request.task}")
        config = settings.ai.provider(request.provider)
        if config is None:
            if request.provider is None:
                raise ApiError(
                    404, "no_provider", "No provider given and no default provider configured."
                )
            raise ApiError(404, "unknown_provider", f"No provider {request.provider!r}.")
        try:
            raw_dir = result_dir(services.data_dir, request.output, request.file, request.variant)
            provider = open_provider(config)
        except ResultError as exc:
            raise _result_error(exc) from exc
        except ProviderError as exc:
            raise ApiError(409, exc.code, exc.message) from exc
        try:
            return services.ai_runs.start(
                raw_dir=raw_dir,
                output=str(request.output),
                file=request.file,
                variant=request.variant,
                task=configured_task(request.task, settings.ai.prompts),
                provider=provider,
                provider_id=config.id,
                min_chars=request.min_chars,
                check_meaning=request.check_meaning,
            )
        except AIRunConflict as exc:
            raise ApiError(409, "ai_run_active", str(exc)) from exc

    @private.get("/ai/runs", response_model=list[AIRun], tags=["ai"])
    def ai_runs(
        output: Annotated[Path | None, Query()] = None,
        file: Annotated[str | None, Query()] = None,
        variant: VariantParam = None,
    ) -> list[AIRun]:
        """Runs since the backend started, newest first (optionally of one file: its
        ``Name.md``, or with ``variant`` its ``Name (engine).md``)."""
        return services.ai_runs.list(None if output is None else str(output), file, variant)

    @private.get(
        "/ai/runs/{run_id}",
        response_model=AIRun,
        tags=["ai"],
        responses={404: {"model": ErrorResponse}},
    )
    def ai_run(run_id: str) -> AIRun:
        try:
            return services.ai_runs.get(run_id)
        except AIRunNotFound as exc:
            raise ApiError(404, "run_not_found", f"No AI run with id {run_id}.") from exc

    @private.post(
        "/ai/runs/{run_id}/cancel",
        response_model=AIRun,
        tags=["ai"],
        responses={404: {"model": ErrorResponse}},
    )
    def cancel_ai_run(run_id: str) -> AIRun:
        """A queued run stops at once; a running one before its next paragraph."""
        try:
            return services.ai_runs.cancel(run_id)
        except AIRunNotFound as exc:
            raise ApiError(404, "run_not_found", f"No AI run with id {run_id}.") from exc

    @private.post(
        "/results/file/ai/export",
        response_model=ReportExportResponse,
        tags=["results", "ai"],
        responses={400: {"model": ErrorResponse}, **result_errors},
    )
    def export_result_ai(
        request: AIExportRequest, settings: Annotated[Settings, Depends(current_settings)]
    ) -> ReportExportResponse:
        """Save an AI result to a ``.md`` file the user chose (never a converted file)."""
        if request.task not in TASKS:
            raise ApiError(404, "unknown_task", f"Unknown AI task: {request.task}")
        try:
            path = export_ai_result(
                services.data_dir,
                request.output,
                request.file,
                configured_task(request.task, settings.ai.prompts),
                request.path,
                request.variant,
            )
        except ResultError as exc:
            raise _result_error(exc) from exc
        return ReportExportResponse(path=str(path))

    binary = {"schema": {"type": "string", "format": "binary"}}

    @private.get(
        "/results/source",
        tags=["results"],
        response_class=FileResponse,
        responses={
            **result_errors,
            200: {
                "content": {
                    "application/octet-stream": binary,
                    **{fmt.media_type: binary for fmt in FORMATS.values()},
                }
            },
        },
    )
    def result_source(
        output: OutputParam, file: FileParam, variant: VariantParam = None
    ) -> FileResponse:
        """The source document of a converted file, served as its format's media type.
        Only the path recorded by its job is served."""
        try:
            path, media_type = source_document(services.data_dir, output, file, variant)
        except ResultError as exc:
            raise _result_error(exc) from exc
        return FileResponse(path, media_type=media_type, headers={"Cache-Control": "no-store"})

    @private.get(
        "/results/source/sheets",
        response_model=list[SheetGrid],
        tags=["results"],
        responses=result_errors,
    )
    def result_source_sheets(
        output: OutputParam, file: FileParam, variant: VariantParam = None
    ) -> list[SheetGrid]:
        """The sheets of a converted workbook's source as grids of displayed cells, capped
        in rows and columns, for the preview."""
        try:
            return source_sheets(services.data_dir, output, file, variant)
        except ResultError as exc:
            raise _result_error(exc) from exc

    @private.get(
        "/results/source/page",
        response_model=PagePreview,
        tags=["results"],
        responses=result_errors,
    )
    def result_source_page(
        output: OutputParam, file: FileParam, variant: VariantParam = None
    ) -> PagePreview:
        """The source of a converted HTML page, without scripts and addresses, for a
        sandboxed frame in the preview."""
        try:
            return source_page(services.data_dir, output, file, variant)
        except ResultError as exc:
            raise _result_error(exc) from exc

    @private.get(
        "/results/source/sections",
        response_model=list[BookSection],
        tags=["results"],
        responses=result_errors,
    )
    def result_source_sections(
        output: OutputParam, file: FileParam, variant: VariantParam = None
    ) -> list[BookSection]:
        """The sections of a converted book's source, in reading order."""
        try:
            return source_sections(services.data_dir, output, file, variant)
        except ResultError as exc:
            raise _result_error(exc) from exc

    @private.get(
        "/results/source/section",
        response_model=PagePreview,
        tags=["results"],
        responses=result_errors,
    )
    def result_source_section(
        output: OutputParam,
        file: FileParam,
        section: Annotated[int, Query(ge=1)],
        variant: VariantParam = None,
    ) -> PagePreview:
        """A section of a converted book's source, without scripts and addresses, for a
        sandboxed frame in the preview."""
        try:
            return source_section(services.data_dir, output, file, section, variant)
        except ResultError as exc:
            raise _result_error(exc) from exc

    @private.get(
        "/results/asset",
        tags=["results"],
        response_class=FileResponse,
        responses={
            **result_errors,
            200: {"content": {media_type: binary for media_type in set(IMAGE_TYPES.values())}},
        },
    )
    def result_asset_file(
        output: OutputParam,
        file: FileParam,
        path: Annotated[str, Query(min_length=1)],
        variant: VariantParam = None,
    ) -> FileResponse:
        """An image linked from a result's raw Markdown, relative to its raw directory."""
        try:
            asset, media_type = result_asset(services.data_dir, output, file, path, variant)
        except ResultError as exc:
            raise _result_error(exc) from exc
        return FileResponse(asset, media_type=media_type, headers={"Cache-Control": "no-store"})

    app.include_router(public)
    app.include_router(private)

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            schema = get_openapi(
                title=app.title,
                version=app.version,
                openapi_version=app.openapi_version,
                routes=app.routes,
            )
            _add_stream_schemas(schema)
            app.openapi_schema = schema
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]
    return app


_RESULT_STATUS = {
    "invalid_path": 400,
    "output_not_found": 404,
    "result_not_found": 404,
    "asset_not_found": 404,
    "source_unknown": 404,
    "source_missing": 404,
    "not_a_workbook": 422,
    "not_a_web_page": 422,
    "not_a_book": 422,
    "section_not_found": 404,
    "source_invalid": 422,
    "result_invalid": 422,
    "not_checked": 404,
    "no_ai_result": 404,
}


def _result_error(exc: ResultError) -> ApiError:
    return ApiError(_RESULT_STATUS.get(exc.code, 400), exc.code, str(exc))


_TOKENIZER_STATUS = {
    "unknown_tokenizer": 404,
    "not_downloaded": 409,
    "broken": 409,
    "download_failed": 502,
}


def _tokenizer_error(exc: TokenizerError) -> ApiError:
    return ApiError(_TOKENIZER_STATUS.get(exc.code, 400), exc.code, str(exc))


def _job_not_found(job_id: str) -> ApiError:
    return ApiError(404, "job_not_found", f"No job with id {job_id}.")


def _add_stream_schemas(schema: dict[str, Any]) -> None:
    """Event models are not used by a JSON route, so FastAPI does not list them."""
    stream = TypeAdapter(JobStreamEvent).json_schema(
        mode="serialization", ref_template="#/components/schemas/{model}"
    )
    components = schema.setdefault("components", {}).setdefault("schemas", {})
    for name, definition in stream.pop("$defs", {}).items():
        components.setdefault(name, definition)
    components["JobStreamEvent"] = stream


def close_app(app: FastAPI, timeout: float = 30.0) -> None:
    """Stop background work (the running job, event streams) before the server exits."""
    services_of(app).close(timeout)
