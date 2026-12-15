"""FastAPI application entry point for the Wiring & Connector Verification API."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
from typing import Any

from fastapi import Body, Depends, FastAPI, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.labels import (
    ErrorCode,
    IdentifierType,
    IdentifierValidationError,
    MappingApprovalStatus,
    identifiers_equal,
    identifier_comparison_key,
    validate_cable_id,
    validate_drawing_id,
    validate_drawing_revision,
    validate_identifier,
    validate_mapping_id,
    validate_project_id,
)
from app.logging_config import (
    configure_logging,
    reset_request_id,
    resolve_request_id,
    set_request_id,
)
from app.models import (
    ApiErrorResponse,
    HealthResponse,
    MappingListResponse,
    VerificationRequest,
    VerificationResponse,
    WiringMapping,
)
from app.storage import (
    JsonMappingRepository,
    MappingRepository,
    StorageError,
    default_mappings_path,
)
from app.verifier import verify_payload

APP_TITLE = "Aircraft Wiring & Connector Verification API"
APP_VERSION = "0.1.0"
APP_DESCRIPTION = (
    "Demonstration backend for validating cable, receptacle, connector, and pin-level "
    "wiring assignments against approved engineering mappings.\n\n"
    "**Verification Outcomes:**\n"
    "- `MATCH`: Uniquely resolved `APPROVED` mapping agrees with all supplied identifiers.\n"
    "- `MISMATCH`: Uniquely resolved `APPROVED` mapping contradicts supplied receptacle, "
    "connector, or pin values.\n"
    "- `BLOCKED`: Safe verification cannot proceed (missing, unknown, unapproved, "
    "revision-mismatched, or ambiguous mappings).\n\n"
    "**Verification Scopes:** `CABLE_TO_RECEPTACLE`, `SINGLE_PIN`, `COMPLETE_MAPPING`.\n\n"
    "> Safety Notice: Identifier `MATCH` confirms mapping agreement only and does not prove "
    "physical connector mating or electrical continuity."
)

logger = logging.getLogger("app.main")

VerifierCallable = Callable[[MappingRepository, object], VerificationResponse]


DEFAULT_CORS_ORIGINS: tuple[str, ...] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)


@dataclass(frozen=True)
class AppConfig:
    """Lightweight standard-library configuration for the FastAPI backend."""

    app_env: str = "development"
    mappings_path: Path = field(default_factory=default_mappings_path)
    log_level: str = "INFO"
    cors_origins: tuple[str, ...] = DEFAULT_CORS_ORIGINS

    @classmethod
    def from_env(cls) -> AppConfig:
        """Load configuration from environment variables with safe demo defaults."""
        app_env = os.getenv("HARNESS_VERIFY_ENV", "development").strip() or "development"
        log_level = os.getenv("HARNESS_VERIFY_LOG_LEVEL", "INFO").strip() or "INFO"
        raw_path = os.getenv("HARNESS_VERIFY_MAPPINGS_PATH", "").strip()
        if raw_path:
            candidate = Path(raw_path)
            if not candidate.is_absolute():
                repo_root = Path(__file__).resolve().parents[2]
                mappings_path = repo_root / candidate
            else:
                mappings_path = candidate
        else:
            mappings_path = default_mappings_path()
        raw_origins = os.getenv("HARNESS_VERIFY_CORS_ORIGINS", "").strip()
        cors_origins = (
            tuple(origin.strip() for origin in raw_origins.split(",") if origin.strip())
            if raw_origins
            else DEFAULT_CORS_ORIGINS
        )
        return cls(
            app_env=app_env,
            mappings_path=mappings_path,
            log_level=log_level,
            cors_origins=cors_origins,
        )


class LivenessResponse(BaseModel):
    """Process liveness payload returned by GET /health."""

    model_config = ConfigDict(extra="forbid")

    status: str = Field(description="Process status ('alive').")
    service: str = Field(description="Service title.")
    version: str = Field(description="Service version.")
    environment: str = Field(description="Configured runtime environment.")


class IdentifierValidationRequest(BaseModel):
    """Request payload for POST /identifiers/validate."""

    model_config = ConfigDict(extra="forbid")

    value: str = Field(description="Raw identifier string to validate without modification.")
    identifier_type: IdentifierType = Field(
        description="Expected identifier namespace (e.g., CABLE, RECEPTACLE, CONNECTOR)."
    )


class IdentifierValidationResponse(BaseModel):
    """Response payload for POST /identifiers/validate."""

    model_config = ConfigDict(extra="forbid")

    valid: bool = Field(description="True only if the identifier satisfies all rules.")
    identifier_type: IdentifierType = Field(description="Validated identifier namespace.")
    value: str = Field(description="Original submitted identifier value.")
    comparison_key: str | None = Field(
        default=None,
        description="Canonical comparison key when valid; omitted when invalid.",
    )
    error_code: ErrorCode | None = Field(
        default=None,
        description="Validation error code when invalid.",
    )
    message: str = Field(description="Human-readable validation outcome.")


class DatasetUnavailableError(Exception):
    """Raised when the mapping repository could not be initialized or accessed."""


class MappingNotFoundError(Exception):
    """Raised when a requested mapping_id does not exist in the repository."""

    def __init__(self, mapping_id: str) -> None:
        super().__init__(f"Mapping '{mapping_id}' was not found.")
        self.mapping_id = mapping_id


def get_repository(request: Request) -> MappingRepository:
    """FastAPI dependency returning the initialized MappingRepository."""
    repository: MappingRepository | None = getattr(request.app.state, "repository", None)
    if repository is None:
        raise DatasetUnavailableError(
            "Wiring mapping dataset is unavailable; verification cannot proceed safely."
        )
    return repository


def get_verifier() -> VerifierCallable:
    """FastAPI dependency returning the safe payload verification entry point."""
    return verify_payload


def _error_json_response(
    *,
    status_code: int,
    error_code: ErrorCode,
    message: str,
    details: list[dict[str, str]] | None = None,
) -> JSONResponse:
    payload = ApiErrorResponse(
        error_code=error_code,
        message=message,
        details=details or [],
    )
    return JSONResponse(status_code=status_code, content=payload.model_dump(mode="json"))


def _register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(IdentifierValidationError)
    async def handle_identifier_validation_error(
        _request: Request,
        exc: IdentifierValidationError,
    ) -> JSONResponse:
        return _error_json_response(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            error_code=exc.error_code,
            message=exc.message,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation_error(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        details: list[dict[str, str]] = []
        for err in exc.errors()[:5]:
            loc = ".".join(str(part) for part in err.get("loc", ())) or "request"
            details.append({"field": loc, "issue": str(err.get("msg", "Invalid value"))})
        return _error_json_response(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            error_code=ErrorCode.MALFORMED_REQUEST,
            message="Request validation failed.",
            details=details,
        )

    @app.exception_handler(MappingNotFoundError)
    async def handle_mapping_not_found(
        _request: Request,
        exc: MappingNotFoundError,
    ) -> JSONResponse:
        return _error_json_response(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.MISSING_MAPPING,
            message=str(exc),
        )

    @app.exception_handler(DatasetUnavailableError)
    async def handle_dataset_unavailable(
        _request: Request,
        exc: DatasetUnavailableError,
    ) -> JSONResponse:
        return _error_json_response(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code=ErrorCode.MISSING_MAPPING,
            message=str(exc),
        )

    @app.exception_handler(StorageError)
    async def handle_storage_error(
        _request: Request,
        exc: StorageError,
    ) -> JSONResponse:
        logger.error("Repository storage failure: %s", exc)
        return _error_json_response(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code=ErrorCode.MISSING_MAPPING,
            message="Wiring mapping dataset is currently unavailable.",
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(
        request: Request,
        _exc: Exception,
    ) -> JSONResponse:
        request_id = getattr(request.state, "request_id", "-")
        token = set_request_id(request_id)
        try:
            logger.exception("Unhandled internal server error.")
        finally:
            reset_request_id(token)
        headers = {"X-Request-ID": request_id} if request_id != "-" else None
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "error_code": "INTERNAL_SERVER_ERROR",
                "message": "An unexpected internal error occurred.",
                "details": [],
            },
            headers=headers,
        )


def _configure_openapi(app: FastAPI) -> None:
    """Attach VerificationRequest schema cleanly to OpenAPI for Swagger UI."""

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
        )
        components = schema.setdefault("components", {}).setdefault("schemas", {})
        if "VerificationRequest" not in components:
            req_schema = VerificationRequest.model_json_schema(
                ref_template="#/components/schemas/{model}"
            )
            nested_defs = req_schema.pop("$defs", {})
            for def_name, def_schema in nested_defs.items():
                components.setdefault(def_name, def_schema)
            components["VerificationRequest"] = req_schema

        verify_op = schema.get("paths", {}).get("/verify", {}).get("post")
        if isinstance(verify_op, dict):
            req_body = verify_op.get("requestBody", {})
            app_json = req_body.get("content", {}).get("application/json")
            if isinstance(app_json, dict):
                app_json["schema"] = {"$ref": "#/components/schemas/VerificationRequest"}

        app.openapi_schema = schema
        return app.openapi_schema

    app.openapi = custom_openapi  # type: ignore[method-assign]


_VERIFY_OPENAPI_EXAMPLES: dict[str, dict[str, Any]] = {
    "cable_to_receptacle_match": {
        "summary": "Cable-to-receptacle MATCH (MAP-001)",
        "value": {
            "project_id": "PRJ-001",
            "drawing_id": "DWG-001",
            "drawing_revision": "REV-A",
            "cable_id": "CBL-001",
            "receptacle_id": "RCP-001",
            "cable_connector_id": "CON-001",
            "receptacle_connector_id": "CON-002",
        },
    },
    "single_pin_match": {
        "summary": "Single-pin verification (MAP-001 pin A1->B1)",
        "value": {
            "project_id": "PRJ-001",
            "drawing_id": "DWG-001",
            "drawing_revision": "REV-A",
            "cable_id": "CBL-001",
            "receptacle_id": "RCP-001",
            "cable_pin": "A1",
            "receptacle_pin": "B1",
        },
    },
    "complete_multi_pin_match": {
        "summary": "Complete multi-pin verification (MAP-001 all pins)",
        "value": {
            "project_id": "PRJ-001",
            "drawing_id": "DWG-001",
            "drawing_revision": "REV-A",
            "cable_id": "CBL-001",
            "receptacle_id": "RCP-001",
            "pin_assignments": [
                {"cable_pin": "A1", "receptacle_pin": "B1"},
                {"cable_pin": "A2", "receptacle_pin": "B2"},
            ],
        },
    },
    "receptacle_mismatch": {
        "summary": "Receptacle MISMATCH (CBL-001 scanned with RCP-002)",
        "value": {
            "project_id": "PRJ-001",
            "drawing_id": "DWG-001",
            "drawing_revision": "REV-A",
            "cable_id": "CBL-001",
            "receptacle_id": "RCP-002",
        },
    },
    "unapproved_blocked": {
        "summary": "Unapproved mapping BLOCKED (MAP-007 PENDING)",
        "value": {
            "project_id": "PRJ-001",
            "drawing_id": "DWG-003",
            "drawing_revision": "REV-A",
            "cable_id": "CBL-006",
            "receptacle_id": "RCP-007",
        },
    },
}


_VERIFY_RESPONSE_EXAMPLES: dict[str, dict[str, Any]] = {
    "match_complete": {
        "summary": "Complete multi-pin MATCH",
        "value": {
            "status": "MATCH",
            "project_id": "PRJ-001",
            "drawing_id": "DWG-001",
            "drawing_revision": "REV-A",
            "cable_id": "CBL-001",
            "receptacle_id": "RCP-001",
            "expected_receptacle_id": "RCP-001",
            "verification_scope": "COMPLETE_MAPPING",
            "mapping_id": "MAP-001",
            "approval_status": "APPROVED",
            "verification_message": (
                "Complete mapping verified for 'MAP-001': all 2 pin assignment(s) match."
            ),
            "error_code": None,
        },
    },
    "mismatch_receptacle": {
        "summary": "Receptacle MISMATCH",
        "value": {
            "status": "MISMATCH",
            "project_id": "PRJ-001",
            "drawing_id": "DWG-001",
            "drawing_revision": "REV-A",
            "cable_id": "CBL-001",
            "receptacle_id": "RCP-002",
            "expected_receptacle_id": "RCP-001",
            "verification_scope": "CABLE_TO_RECEPTACLE",
            "mapping_id": "MAP-001",
            "approval_status": "APPROVED",
            "verification_message": (
                "Cable 'CBL-001' is mapped to receptacle 'RCP-001', not 'RCP-002'."
            ),
            "error_code": "CABLE_RECEPTACLE_MISMATCH",
        },
    },
    "blocked_unapproved": {
        "summary": "Unapproved mapping BLOCKED",
        "value": {
            "status": "BLOCKED",
            "project_id": "PRJ-001",
            "drawing_id": "DWG-003",
            "drawing_revision": "REV-A",
            "cable_id": "CBL-006",
            "receptacle_id": "RCP-007",
            "verification_scope": "CABLE_TO_RECEPTACLE",
            "mapping_id": "MAP-007",
            "approval_status": "PENDING",
            "verification_message": (
                "Mapping 'MAP-007' is 'PENDING' and is not approved for verification."
            ),
            "error_code": "UNAPPROVED_MAPPING",
        },
    },
}


def create_app(
    *,
    config: AppConfig | None = None,
    repository: MappingRepository | None = None,
) -> FastAPI:
    """Create and configure a FastAPI application instance."""
    active_config = config or AppConfig.from_env()
    configure_logging(active_config.log_level)

    app = FastAPI(
        title=APP_TITLE,
        description=APP_DESCRIPTION,
        version=APP_VERSION,
        responses={
            422: {
                "model": ApiErrorResponse,
                "description": "Invalid request or identifier.",
                "content": {
                    "application/json": {
                        "example": {
                            "error_code": "MALFORMED_REQUEST",
                            "message": "Request validation failed.",
                            "details": [{"field": "body", "issue": "Input should be a valid dict"}],
                        }
                    }
                },
            },
            503: {
                "model": ApiErrorResponse,
                "description": "Mapping dataset unavailable.",
                "content": {
                    "application/json": {
                        "example": {
                            "error_code": "MISSING_MAPPING",
                            "message": (
                                "Wiring mapping dataset is unavailable; "
                                "verification cannot proceed safely."
                            ),
                            "details": [],
                        }
                    }
                },
            },
        },
    )
    app.state.config = active_config
    app.state.repository = repository
    app.state.startup_error = None

    logger.info(
        "Initializing application: env=%s version=%s",
        active_config.app_env,
        APP_VERSION,
    )

    if repository is None:
        try:
            loaded_repo = JsonMappingRepository(active_config.mappings_path)
            app.state.repository = loaded_repo
            metadata = loaded_repo.get_dataset_metadata()
            logger.info(
                "Dataset loaded: name=%s total_mappings=%d demo=%s",
                metadata.dataset_name,
                metadata.total_mappings,
                metadata.is_demonstration_data,
            )
        except StorageError as exc:
            app.state.startup_error = str(exc)
            logger.error("Failed to load mapping dataset at startup: %s", exc)

    @app.middleware("http")
    async def request_correlation_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Any]],
    ) -> Any:
        request_id = resolve_request_id(request.headers.get("X-Request-ID"))
        request.state.request_id = request_id
        token = set_request_id(request_id)
        logger.info("Request received: method=%s path=%s", request.method, request.url.path)
        try:
            response = await call_next(request)
        finally:
            reset_request_id(token)
        response.headers["X-Request-ID"] = request_id
        return response

    if active_config.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(active_config.cors_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Content-Type", "X-Request-ID"],
            expose_headers=["X-Request-ID"],
        )

    _register_exception_handlers(app)

    @app.get(
        "/health",
        response_model=LivenessResponse,
        tags=["Health"],
        summary="Process liveness check",
    )
    async def health_liveness(request: Request) -> LivenessResponse:
        """Report whether the API process is running (does not verify dataset readiness)."""
        cfg: AppConfig = request.app.state.config
        return LivenessResponse(
            status="alive",
            service=APP_TITLE,
            version=APP_VERSION,
            environment=cfg.app_env,
        )

    @app.get(
        "/health/ready",
        response_model=HealthResponse,
        tags=["Health"],
        summary="Application and dataset readiness check",
    )
    async def health_readiness(
        repo: MappingRepository = Depends(get_repository),
    ) -> HealthResponse:
        """Verify that the mapping repository is loaded and valid for verification."""
        metadata = repo.get_dataset_metadata()
        return HealthResponse(
            status="ready",
            service=APP_TITLE,
            version=APP_VERSION,
            mappings_loaded=metadata.total_mappings,
        )

    @app.get(
        "/mappings",
        response_model=MappingListResponse,
        tags=["Mappings"],
        summary="List wiring mappings with optional filters",
    )
    async def list_mappings(
        project_id: str | None = Query(default=None, description="Filter by project ID (PRJ-001)."),
        drawing_id: str | None = Query(default=None, description="Filter by drawing ID (DWG-001)."),
        drawing_revision: str | None = Query(
            default=None, description="Filter by drawing revision (REV-A)."
        ),
        cable_id: str | None = Query(default=None, description="Filter by cable ID (CBL-001)."),
        approval_status: MappingApprovalStatus | None = Query(
            default=None, description="Filter by approval status."
        ),
        repo: MappingRepository = Depends(get_repository),
    ) -> MappingListResponse:
        """Retrieve wiring mappings deterministically filtered by optional criteria."""
        valid_project = validate_project_id(project_id) if project_id is not None else None
        valid_drawing = validate_drawing_id(drawing_id) if drawing_id is not None else None
        valid_revision = (
            validate_drawing_revision(drawing_revision)
            if drawing_revision is not None
            else None
        )
        valid_cable = validate_cable_id(cable_id) if cable_id is not None else None

        if valid_cable is not None:
            mappings = repo.get_by_cable(
                valid_cable,
                project_id=valid_project,
                drawing_id=valid_drawing,
                drawing_revision=valid_revision,
            )
        else:
            mappings = repo.get_all()
            if valid_project is not None:
                mappings = [
                    m for m in mappings
                    if identifiers_equal(m.project_id, valid_project, IdentifierType.PROJECT)
                ]
            if valid_drawing is not None:
                mappings = [
                    m for m in mappings
                    if identifiers_equal(m.drawing_id, valid_drawing, IdentifierType.DRAWING)
                ]
            if valid_revision is not None:
                mappings = [
                    m for m in mappings
                    if identifiers_equal(
                        m.drawing_revision,
                        valid_revision,
                        IdentifierType.DRAWING_REVISION,
                    )
                ]

        if approval_status is not None:
            mappings = [m for m in mappings if m.approval_status is approval_status]

        return MappingListResponse(total=len(mappings), mappings=mappings)

    @app.get(
        "/mappings/{mapping_id}",
        response_model=WiringMapping,
        tags=["Mappings"],
        summary="Retrieve a single mapping by ID",
        responses={404: {"model": ApiErrorResponse, "description": "Mapping not found."}},
    )
    async def get_mapping(
        mapping_id: str,
        repo: MappingRepository = Depends(get_repository),
    ) -> WiringMapping:
        """Return one wiring mapping by its unique mapping_id, or 404 if not found."""
        validated_id = validate_mapping_id(mapping_id)
        mapping = repo.get_by_mapping_id(validated_id)
        if mapping is None:
            raise MappingNotFoundError(validated_id)
        return mapping

    @app.post(
        "/identifiers/validate",
        response_model=IdentifierValidationResponse,
        tags=["Identifiers"],
        summary="Validate an identifier against namespace rules",
    )
    async def validate_identifier_endpoint(
        body: IdentifierValidationRequest,
    ) -> IdentifierValidationResponse:
        """Validate an identifier without silently altering malformed inputs."""
        try:
            validated = validate_identifier(body.value, body.identifier_type)
            comparison_key = identifier_comparison_key(validated, body.identifier_type)
            return IdentifierValidationResponse(
                valid=True,
                identifier_type=body.identifier_type,
                value=validated,
                comparison_key=comparison_key,
                error_code=None,
                message=f"Identifier '{validated}' is valid for {body.identifier_type.value}.",
            )
        except IdentifierValidationError as exc:
            return IdentifierValidationResponse(
                valid=False,
                identifier_type=body.identifier_type,
                value=body.value,
                comparison_key=None,
                error_code=exc.error_code,
                message=exc.message,
            )

    @app.post(
        "/verify",
        response_model=VerificationResponse,
        tags=["Verification"],
        summary="Verify cable-to-receptacle and optional pin assignments",
        responses={
            200: {
                "description": "Verification evaluated (MATCH, MISMATCH, or BLOCKED).",
                "content": {"application/json": {"examples": _VERIFY_RESPONSE_EXAMPLES}},
            }
        },
    )
    async def verify_endpoint(
        payload: dict[str, Any] = Body(..., openapi_examples=_VERIFY_OPENAPI_EXAMPLES),
        repo: MappingRepository = Depends(get_repository),
        verifier: VerifierCallable = Depends(get_verifier),
    ) -> VerificationResponse:
        """Verify scanned identifiers against approved wiring mappings.

        Returns HTTP 200 with a domain VerificationStatus (`MATCH`, `MISMATCH`, or `BLOCKED`)
        and machine-readable `error_code` when verification fails or is blocked.
        """
        return verifier(repo, payload)

    _configure_openapi(app)
    return app


app = create_app()

__all__ = [
    "APP_DESCRIPTION",
    "APP_TITLE",
    "APP_VERSION",
    "AppConfig",
    "DatasetUnavailableError",
    "IdentifierValidationRequest",
    "IdentifierValidationResponse",
    "LivenessResponse",
    "MappingNotFoundError",
    "create_app",
    "get_repository",
    "get_verifier",
]
