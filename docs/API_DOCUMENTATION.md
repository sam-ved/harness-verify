# API Documentation

This document describes the implemented HTTP endpoints, schemas, status codes, and verification semantics for the **Aircraft Wiring & Connector Verification API** (`v0.1.0`) implemented in [server/app/main.py](file:///f:/harness-verify/server/app/main.py).

> **Safety Notice:** An identifier `MATCH` confirms only that submitted identifiers agree with an `APPROVED` wiring mapping record. It does **not** prove physical connector seating, locking engagement, or electrical continuity.

---

## Interactive Documentation

When the server is running locally (default `http://127.0.0.1:8000`):

- **Swagger UI:** `GET /docs`
- **OpenAPI Schema:** `GET /openapi.json`

Every HTTP response includes an `X-Request-ID` correlation header (echoing a valid incoming `X-Request-ID` header or generating a new 12-character hex ID).

---

## HTTP Status Code Semantics

| Scenario | HTTP Status | Rationale |
|---|---:|---|
| Endpoint request succeeded (`GET`, `/identifiers/validate`) | `200` | Standard success |
| `POST /verify` result `MATCH` | `200` | Valid verification evaluation completed |
| `POST /verify` result `MISMATCH` | `200` | Valid verification evaluation completed; supplied data contradicts approved mapping |
| `POST /verify` result `BLOCKED` | `200` | Valid verification evaluation completed; safe verification cannot proceed |
| Mapping ID not found (`GET /mappings/{mapping_id}`) | `404` | Requested resource does not exist |
| Invalid HTTP request structure, query filter, or JSON syntax | `422` | Transport/request schema validation failure |
| Mapping dataset missing, invalid, or storage failure | `503` | Service cannot safely verify without valid mapping data |
| Unexpected unhandled exception | `500` | Internal failure (stack traces and file paths withheld) |

`MISMATCH` and `BLOCKED` return HTTP `200` because the verification request itself was processed cleanly; the domain outcome (`status` + `error_code`) is carried in the `VerificationResponse` body.

---

## Consistent Error Payload (`ApiErrorResponse`)

Non-`200` errors return a structured JSON body without Python tracebacks or filesystem paths:

```json
{
  "error_code": "MISSING_MAPPING",
  "message": "Mapping 'MAP-999' was not found.",
  "details": []
}
```

For unexpected `500` errors, `error_code` is `"INTERNAL_SERVER_ERROR"`.

---

## Endpoints

### 1. `GET /health` — Process Liveness

Reports whether the FastAPI process is running. Does **not** assert that the mapping dataset is loaded.

**Response (`200`):**
```json
{
  "status": "alive",
  "service": "Aircraft Wiring & Connector Verification API",
  "version": "0.1.0",
  "environment": "development"
}
```

### 2. `GET /health/ready` — Application Readiness

Verifies that the `MappingRepository` is initialized and loaded with validated mapping data. Returns `503` (`ApiErrorResponse`) if the dataset is missing or invalid.

**Response (`200`):**
```json
{
  "status": "ready",
  "service": "Aircraft Wiring & Connector Verification API",
  "version": "0.1.0",
  "mappings_loaded": 10
}
```

### 3. `GET /mappings` — List Wiring Mappings

Returns mappings in deterministic order (`project_id`, `drawing_id`, `drawing_revision`, `mapping_id`).

**Optional Query Parameters:**
- `project_id` (for example, `PRJ-001`)
- `drawing_id` (for example, `DWG-001`)
- `drawing_revision` (for example, `REV-A`)
- `cable_id` (for example, `CBL-001`)
- `approval_status` (`APPROVED`, `PENDING`, `DRAFT`, `DEPRECATED`, `REVOKED`)

Invalid identifier filters return `422` (`ApiErrorResponse`).

**Response (`200`):**
```json
{
  "total": 1,
  "mappings": [
    {
      "mapping_id": "MAP-001",
      "project_id": "PRJ-001",
      "drawing_id": "DWG-001",
      "drawing_revision": "REV-A",
      "cable_id": "CBL-001",
      "cable_connector_id": "CON-001",
      "cable_connector_type": "CIRCULAR",
      "receptacle_id": "RCP-001",
      "receptacle_connector_id": "CON-002",
      "receptacle_connector_type": "CIRCULAR",
      "pin_assignments": [
        { "cable_pin": "A1", "receptacle_pin": "B1", "signal_name": "DEMO_PWR_28V" },
        { "cable_pin": "A2", "receptacle_pin": "B2", "signal_name": "DEMO_PWR_RTN" }
      ],
      "approval_status": "APPROVED"
    }
  ]
}
```

### 4. `GET /mappings/{mapping_id}` — Get Single Mapping

Returns one `WiringMapping` by `mapping_id` (`200`), `404` if not found, or `422` if `mapping_id` syntax is invalid.

### 5. `POST /identifiers/validate` — Validate Identifier

Validates an identifier string against a specific `IdentifierType` namespace without silently modifying malformed input.

**Request:**
```json
{
  "value": "CBL-001",
  "identifier_type": "CABLE"
}
```
Supported `identifier_type` values: `PROJECT`, `MAPPING`, `CABLE`, `RECEPTACLE`, `CONNECTOR`, `DRAWING`, `DRAWING_REVISION`.

**Response (`200`, valid):**
```json
{
  "valid": true,
  "identifier_type": "CABLE",
  "value": "CBL-001",
  "comparison_key": "CBL-001",
  "error_code": null,
  "message": "Identifier 'CBL-001' is valid for CABLE."
}
```

**Response (`200`, invalid input string):**
```json
{
  "valid": false,
  "identifier_type": "CABLE",
  "value": "cbl-001",
  "comparison_key": null,
  "error_code": "INVALID_IDENTIFIER_CASE",
  "message": "Identifier must use uppercase letters only."
}
```

### 6. `POST /verify` — Verify Cable, Connectors, and Pins

Delegates directly to `verify_payload(repository, payload)` in [server/app/verifier.py](file:///f:/harness-verify/server/app/verifier.py).

**Verification Scopes (`VerificationScope`):**
- `CABLE_TO_RECEPTACLE` (default when no pin fields are supplied): Checks cable, receptacle, and any supplied connector IDs. Does **not** claim pins were verified.
- `SINGLE_PIN` (default when `cable_pin` and `receptacle_pin` are supplied): Verifies one pin pair and explicitly notes when a multi-pin mapping was only partially checked.
- `COMPLETE_MAPPING` (default when `pin_assignments` list is supplied): Verifies all expected pin pairs; returns `BLOCKED` (`MISSING_PIN_REFERENCE`) if any expected pin is omitted and `MISMATCH` (`PIN_MISMATCH`) if any pin contradicts the mapping.

**Example Request (Complete Multi-Pin Verification):**
```json
{
  "project_id": "PRJ-001",
  "drawing_id": "DWG-001",
  "drawing_revision": "REV-A",
  "cable_id": "CBL-001",
  "receptacle_id": "RCP-001",
  "cable_connector_id": "CON-001",
  "receptacle_connector_id": "CON-002",
  "pin_assignments": [
    { "cable_pin": "A1", "receptacle_pin": "B1" },
    { "cable_pin": "A2", "receptacle_pin": "B2" }
  ]
}
```

**Example Response (`MATCH`):**
```json
{
  "status": "MATCH",
  "project_id": "PRJ-001",
  "drawing_id": "DWG-001",
  "drawing_revision": "REV-A",
  "cable_id": "CBL-001",
  "receptacle_id": "RCP-001",
  "expected_receptacle_id": "RCP-001",
  "expected_cable_connector_id": "CON-001",
  "expected_receptacle_connector_id": "CON-002",
  "expected_pin_assignments": [
    { "cable_pin": "A1", "receptacle_pin": "B1", "signal_name": "DEMO_PWR_28V" },
    { "cable_pin": "A2", "receptacle_pin": "B2", "signal_name": "DEMO_PWR_RTN" }
  ],
  "verified_pin_assignment": null,
  "verification_scope": "COMPLETE_MAPPING",
  "pin_comparison_results": [
    {
      "cable_pin": "A1",
      "receptacle_pin": "B1",
      "expected_receptacle_pin": "B1",
      "status": "MATCH",
      "message": "Cable pin 'A1' matches receptacle pin 'B1'."
    },
    {
      "cable_pin": "A2",
      "receptacle_pin": "B2",
      "expected_receptacle_pin": "B2",
      "status": "MATCH",
      "message": "Cable pin 'A2' matches receptacle pin 'B2'."
    }
  ],
  "mapping_id": "MAP-001",
  "approval_status": "APPROVED",
  "verification_message": "Complete mapping verified for 'MAP-001': all 2 pin assignment(s) match.",
  "error_code": null,
  "safety_notice": "Identifier match confirms mapping agreement only; physical mating and electrical continuity are not verified."
}
```

**Common `VerificationStatus` + `ErrorCode` Outcomes:**
- `MATCH` (`error_code: null`): Unique `APPROVED` mapping matches supplied scope and identifiers.
- `MISMATCH`: `CABLE_RECEPTACLE_MISMATCH`, `CONNECTOR_MISMATCH`, `PIN_MISMATCH`.
- `BLOCKED`: `MISSING_MAPPING`, `REVISION_MISMATCH`, `UNKNOWN_CABLE_ID`, `UNKNOWN_RECEPTACLE_ID`, `AMBIGUOUS_MAPPING`, `UNAPPROVED_MAPPING`, `MISSING_PIN_REFERENCE`, `DUPLICATE_PIN_ASSIGNMENT`, `CONFLICTING_PIN_ASSIGNMENT`, `MISSING_CABLE_ID`, `MISSING_RECEPTACLE_ID`, `MALFORMED_REQUEST`, or identifier `ErrorCode`s.
