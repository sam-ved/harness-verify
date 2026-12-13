# Technical Decisions Log

This document records the engineering decisions implemented in Phase 1 of the **Aircraft Wiring & Connector Verification System**. Every item reflects code actually implemented and verified in `server/`.

---

## Decision Summary

| Decision | Selected Approach | Alternative Considered | Reason Selected |
|---|---|---|---|
| Web framework | FastAPI (`0.115.0`) | Flask / Django | Native Pydantic v2 integration, dependency injection, automatic OpenAPI/Swagger UI |
| Schema validation | Pydantic (`2.10.6`) + `labels.py` | Manual `dict` validation | Strict `extra="forbid"` schemas, typed errors, JSON round-trips, zero silent coercion |
| Dependency injection | FastAPI `Depends` + `create_app()` | Global module singletons | Isolates repositories/verifiers per app instance for tests without mutating globals |
| Verification boundary | Separate `verifier.py` | Logic inside route handlers | Keeps deterministic verification HTTP-independent and directly unit-testable |
| Storage abstraction | `MappingRepository` `Protocol` | Direct file reads in routes/verifier | Allows future DB replacement without touching verification or HTTP logic |
| Initial storage | JSON (`wiring_mappings.json`) | SQLite / PostgreSQL | Human-inspectable, Git-diffable demonstration dataset aligned with Phase 2 output |
| Verification HTTP status | `200` for `MATCH`/`MISMATCH`/`BLOCKED` | `400`/`409` for `MISMATCH`/`BLOCKED` | Distinguishes valid domain evaluation outcomes from HTTP transport/schema errors |
| Logging | Stdlib `logging` + `contextvars` | `loguru` / `structlog` | Zero external dependencies, built-in `X-Request-ID` correlation across modules |
| Matching logic & DB/AI | Pure deterministic rules; no DB/AI | ML/fuzzy matching or ORM | Safety-critical verification must never guess; Phase 1 keeps dependencies minimal |

---

## Detailed Architectural Explanations

### 1. Why FastAPI was selected
FastAPI provides typed request/response contracts, automatic OpenAPI 3.1 / Swagger UI (`/docs`, `/openapi.json`) for founder and stakeholder demonstrations, lightweight dependency injection (`Depends`), and `TestClient` integration without manual boilerplate. Flask would require third-party extensions for schema validation and OpenAPI generation.

### 2. Why Pydantic validation is used
Pydantic v2 (`BaseModel`, `ConfigDict(extra="forbid")`) enforces strict schema shapes across dataset loading (`WiringMappingDataset`, `WiringMapping`) and API boundaries (`VerificationRequest`, `VerificationResponse`, `ApiErrorResponse`). Combined with `mode="before"` validators delegating to [server/app/labels.py](file:///f:/harness-verify/server/app/labels.py), invalid inputs (lowercase IDs, whitespace, unsupported separators, duplicate/conflicting pin assignments) are rejected loudly rather than silently coerced.

### 3. Why dependency injection is used
`create_app(config=..., repository=...)` initializes `JsonMappingRepository` once at app startup (not per request), while routes resolve dependencies through `Depends(get_repository)` and `Depends(get_verifier)`. Tests can swap in temporary JSON repositories or fault-injecting stubs via `create_app()` or `app.dependency_overrides` without touching production code or global mutable state.

### 4. Why the verifier is separate from API routes
[server/app/verifier.py](file:///f:/harness-verify/server/app/verifier.py) contains zero FastAPI or HTTP imports. `verify_connection()` and `verify_payload()` operate purely on domain models and `MappingRepository`. This guarantees deterministic verification logic can be tested directly, reused in future CLI or batch tools, and reviewed independently of HTTP transport concerns.

### 5. Why the repository abstraction is retained
`MappingRepository` (`typing.Protocol` in [server/app/storage.py](file:///f:/harness-verify/server/app/storage.py)) defines deterministic query methods (`get_all`, `get_by_mapping_id`, `get_by_project`, `get_by_drawing`, `get_by_drawing_revision`, `get_by_cable`) and deep-copy isolation. Replacing `JsonMappingRepository` with a database-backed repository requires implementing the same protocol—no changes to `verifier.py` or HTTP routes.

### 6. Why JSON remains the initial storage format
For Phase 1 demonstration, [samples/wiring_mappings.json](file:///f:/harness-verify/samples/wiring_mappings.json) is directly readable during code reviews, easy to version and validate against `WiringMappingDataset`, and avoids premature database migrations or operational setup while Phase 2 (PDF extraction) is still upcoming.

### 7. Why `MISMATCH` and `BLOCKED` use domain-level response statuses (HTTP `200`)
A `MISMATCH` or `BLOCKED` outcome means the verification engine successfully evaluated the submitted identifiers against approved engineering records and reached a safety decision. Returning HTTP `200` with `VerificationResponse.status` and `error_code` avoids conflating domain verification results with transport failures (`422` malformed JSON, `404` missing resource, `503` dataset unavailable, `500` unexpected error).

### 8. Why standard-library logging is sufficient at this stage
[server/app/logging_config.py](file:///f:/harness-verify/server/app/logging_config.py) uses Python's built-in `logging` and `contextvars` to attach `request_id` (`X-Request-ID`) consistently across middleware (`app.main`) and verification logs (`app.verifier`). This avoids external logging dependencies while keeping diagnostic logs structured and free of secrets. Note: application logs are diagnostic only and do not constitute a persistent audit database.

### 9. Why no database or AI dependency was introduced
Safety-critical cable-to-receptacle matching must be 100% deterministic and reproducible from approved records; fuzzy or AI-based matching is explicitly excluded from the verification engine. Deferring database drivers until persistent multi-user storage is needed keeps Phase 1 lean and easy to audit.

---

## Dependency Justifications ([server/requirements.txt](file:///f:/harness-verify/server/requirements.txt))

| Package | Version | Role | Why Required / Why Simpler Alternative Rejected |
|---|---|---|---|
| `fastapi` | `==0.115.0` | Web API framework | Provides routing, DI, OpenAPI/Swagger UI; stdlib `http.server` lacks routing, DI, and OpenAPI. |
| `pydantic` | `==2.10.6` | Schema validation & JSON serialization | Enforces strict models and `extra="forbid"`; manual dict checks duplicate boilerplate and risk silent field drift. |
| `uvicorn` | `==0.30.6` | ASGI server | Required to run FastAPI locally on Windows 11; FastAPI does not bundle an ASGI server. |
| `httpx` | `==0.27.2` | HTTP client used by FastAPI `TestClient` | Required runtime dependency of `starlette.testclient.TestClient` for API integration tests. |
| `pytest` | `==8.3.4` | Development test runner | Standard Python test runner requested for development; complements `unittest.TestCase` tests. |
| `flake8` | `==7.3.0` | Development linter | Enforces consistent formatting, unused-import checks, and line-length hygiene across backend modules. |
