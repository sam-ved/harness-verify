# Windows 11 Demonstration Guide

This guide walks through setting up, starting, and demonstrating the Phase 1 backend on Windows 11 using PowerShell. All sample data in [wiring_mappings.json](file:///f:/harness-verify/samples/wiring_mappings.json) is fictional demonstration data.

---

## 1. Environment Setup (Windows 11 PowerShell)

From the repository root (`f:\harness-verify`):

```powershell
# 1. Create a virtual environment
python -m venv .venv

# 2. Activate the virtual environment in PowerShell
.\.venv\Scripts\Activate.ps1

# 3. Install pinned backend and test dependencies
pip install -r server\requirements.txt
```

Optional environment variables (defaults are safe for local demo; see [.env.example](file:///f:/harness-verify/.env.example)):
- `HARNESS_VERIFY_ENV` (default: `development`)
- `HARNESS_VERIFY_MAPPINGS_PATH` (default: `samples/wiring_mappings.json`)
- `HARNESS_VERIFY_LOG_LEVEL` (default: `INFO`)

---

## 2. Start the FastAPI Application

From `f:\harness-verify\server`:

```powershell
cd server
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Open Swagger UI in a browser:
- Swagger UI: `http://127.0.0.1:8000/docs`
- OpenAPI JSON: `http://127.0.0.1:8000/openapi.json`

---

## 3. Run Automated Tests & Linter

From `f:\harness-verify\server`:

```powershell
# Run unit & API integration tests (unittest)
python -m unittest discover -s tests -v

# Or with pytest (when installed from server\requirements.txt)
pytest -v

# Run flake8 linter
python -m flake8 --max-line-length=100 app tests
```

---

## 4. Founder Demonstration Sequence (PowerShell)

Open a second PowerShell window while `uvicorn` is running on `http://127.0.0.1:8000`.

### Step 1: Check API Liveness (`GET /health`)
```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8000/health" -Method Get
```
Expected: `status = "alive"`. Confirms the web process is running (does not assert dataset health).

### Step 2: Check Application Readiness (`GET /health/ready`)
```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8000/health/ready" -Method Get
```
Expected: `status = "ready"`, `mappings_loaded = 10`. Confirms the JSON dataset loaded and passed schema + integrity validation.

### Step 3: Retrieve the Demonstration Dataset (`GET /mappings`)
```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8000/mappings" -Method Get | ConvertTo-Json -Depth 6
```
Expected: `total = 10` fictional mappings across `PRJ-001` and `PRJ-002`.

### Step 4: Validate a Cable Identifier (`POST /identifiers/validate`)
```powershell
$idBody = @{ value = "CBL-001"; identifier_type = "CABLE" } | ConvertTo-Json
Invoke-RestMethod -Uri "http://127.0.0.1:8000/identifiers/validate" -Method Post -ContentType "application/json" -Body $idBody
```
Expected: `valid = true`, `comparison_key = "CBL-001"`. Try `"cbl-001"` to show lowercase inputs are rejected (`INVALID_IDENTIFIER_CASE`) rather than silently corrected.

### Step 5: Correct Cable-to-Receptacle Verification (`MATCH`)
```powershell
$matchBody = @{
    project_id = "PRJ-001"
    drawing_id = "DWG-001"
    drawing_revision = "REV-A"
    cable_id = "CBL-001"
    receptacle_id = "RCP-001"
    cable_connector_id = "CON-001"
    receptacle_connector_id = "CON-002"
} | ConvertTo-Json
Invoke-RestMethod -Uri "http://127.0.0.1:8000/verify" -Method Post -ContentType "application/json" -Body $matchBody
```
Expected: `status = "MATCH"`, `verification_scope = "CABLE_TO_RECEPTACLE"`, `error_code = null`, plus `safety_notice` clarifying physical mating/continuity are not verified.

### Step 6: Incorrect Receptacle Verification (`MISMATCH`)
```powershell
$mismatchBody = @{
    project_id = "PRJ-001"
    drawing_id = "DWG-001"
    drawing_revision = "REV-A"
    cable_id = "CBL-001"
    receptacle_id = "RCP-002"
} | ConvertTo-Json
Invoke-RestMethod -Uri "http://127.0.0.1:8000/verify" -Method Post -ContentType "application/json" -Body $mismatchBody
```
Expected: HTTP `200`, `status = "MISMATCH"`, `error_code = "CABLE_RECEPTACLE_MISMATCH"`, `expected_receptacle_id = "RCP-001"`.

### Step 7: Single-Pin Verification (`SINGLE_PIN`)
```powershell
$singlePinBody = @{
    project_id = "PRJ-001"
    drawing_id = "DWG-001"
    drawing_revision = "REV-A"
    cable_id = "CBL-001"
    receptacle_id = "RCP-001"
    cable_pin = "A1"
    receptacle_pin = "B1"
} | ConvertTo-Json
Invoke-RestMethod -Uri "http://127.0.0.1:8000/verify" -Method Post -ContentType "application/json" -Body $singlePinBody
```
Expected: `status = "MATCH"`, `verification_scope = "SINGLE_PIN"`, message noting `1 of 2` pins checked (`full multi-pin mapping not verified`).

### Step 8: Complete Multi-Pin Verification (`COMPLETE_MAPPING`)
```powershell
$completeBody = @{
    project_id = "PRJ-001"
    drawing_id = "DWG-001"
    drawing_revision = "REV-A"
    cable_id = "CBL-001"
    receptacle_id = "RCP-001"
    pin_assignments = @(
        @{ cable_pin = "A1"; receptacle_pin = "B1" },
        @{ cable_pin = "A2"; receptacle_pin = "B2" }
    )
} | ConvertTo-Json -Depth 4
Invoke-RestMethod -Uri "http://127.0.0.1:8000/verify" -Method Post -ContentType "application/json" -Body $completeBody
```
Expected: `status = "MATCH"`, `verification_scope = "COMPLETE_MAPPING"`, `pin_comparison_results` containing two `MATCH` items.

### Step 9: Unapproved Mapping (`BLOCKED`)
```powershell
$pendingBody = @{
    project_id = "PRJ-001"
    drawing_id = "DWG-003"
    drawing_revision = "REV-A"
    cable_id = "CBL-006"
    receptacle_id = "RCP-007"
} | ConvertTo-Json
Invoke-RestMethod -Uri "http://127.0.0.1:8000/verify" -Method Post -ContentType "application/json" -Body $pendingBody
```
Expected: `status = "BLOCKED"`, `error_code = "UNAPPROVED_MAPPING"`, `approval_status = "PENDING"`.

### Step 10: Ambiguous Mapping (`BLOCKED`)
Because [wiring_mappings.json](file:///f:/harness-verify/samples/wiring_mappings.json) intentionally avoids unintended same-revision conflicts, demonstrate ambiguity in either of two ways:

1. **Omit `drawing_revision` for `CBL-004` on `DWG-002`** (which has both `REV-A` and `REV-B` in the demonstration dataset):
   ```powershell
   $missingRevBody = @{
       project_id = "PRJ-001"
       drawing_id = "DWG-002"
       cable_id = "CBL-004"
       receptacle_id = "RCP-005"
   } | ConvertTo-Json
   Invoke-RestMethod -Uri "http://127.0.0.1:8000/verify" -Method Post -ContentType "application/json" -Body $missingRevBody
   ```
   Expected: `status = "BLOCKED"`, `error_code = "AMBIGUOUS_MAPPING"`.

2. **Conflicting same-revision dataset test:** Point `HARNESS_VERIFY_MAPPINGS_PATH` to a temporary JSON file containing two mappings for `CBL-001` in `PRJ-001`/`DWG-001`/`REV-A` (as exercised in [server/tests/test_api.py](file:///f:/harness-verify/server/tests/test_api.py)). Expected: `status = "BLOCKED"`, `error_code = "AMBIGUOUS_MAPPING"`.
