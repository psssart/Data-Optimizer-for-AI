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
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from dataopt.core.inspection import InspectionResult, inspect_pdf
from dataopt.core.manifest import Manifest
from dataopt.core.scanner import ScanConfigError, ScanOptions, scan_directory
from dataopt.core.settings import Settings, SettingsError, load_settings, save_settings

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
    output: Path
    options: ScanOptions | None = None
    """Overrides the scan options from the settings file for this request."""


class InspectRequest(BaseModel):
    path: Path
    extract_text: bool = False
    password: str | None = None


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
        return inspect_pdf(
            request.path,
            extract_text=request.extract_text,
            min_chars_per_page=settings.inspection.min_chars_per_page,
            password=request.password,
        )

    app.include_router(public)
    app.include_router(private)
    return app
