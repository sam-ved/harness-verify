# Demonstration Wiring Mapping Dataset Schema

> **Notice:** All identifiers, pin assignments, drawings, and metadata in [wiring_mappings.json](file:///f:/harness-verify/samples/wiring_mappings.json) are fictional demonstration data created strictly for software verification testing. They do not represent real aircraft engineering data.

## 1. Purpose of the Dataset

`samples/wiring_mappings.json` provides a self-contained, human-inspectable dataset of 10 fictional cable-to-receptacle wiring mappings used to demonstrate and test:

- Single-pin and multi-pin harness connections.
- Multi-project and multi-drawing filtering.
- Drawing revision transitions (for example, `REV-A` superseded by `REV-B`).
- Approval lifecycle enforcement (`APPROVED`, `PENDING`, `DRAFT`, `DEPRECATED`, `REVOKED`).
- Provenance and review metadata matching the future Phase 2 PDF-extraction pipeline.

## 2. Root JSON Structure

The root value must be a JSON object validated by `WiringMappingDataset` in [server/app/models.py](file:///f:/harness-verify/server/app/models.py):

| Field | Type | Required | Description |
|---|---|---|---|
| `dataset_name` | `string` | Yes | Human-readable dataset title (non-empty, max 512 chars). |
| `schema_version` | `string` | Yes | Semantic version of the dataset structure (for example, `"1.0.0"`). |
| `is_demonstration_data` | `boolean` | No (default `true`) | Indicates whether records are demonstration data rather than controlled production data. |
| `disclaimer` | `string` | Yes | Explicit safety/usage disclaimer for the dataset. |
| `mappings` | `array[WiringMapping]` | Yes | Ordered list of wiring mapping objects. |

Unknown fields at the root or nested object levels are rejected (`extra="forbid"`).

## 3. Meaning of Every Mapping Field (`WiringMapping`)

| Field | Type | Required | Validation / Convention | Description |
|---|---|---|---|---|
| `mapping_id` | `string` | Yes | `MAP-` prefix, uppercase ASCII, max 64 chars | Unique identifier for the mapping record. |
| `project_id` | `string` | Yes | `PRJ-` prefix, uppercase ASCII, max 64 chars | Project identifier scoping the drawing and harness. |
| `drawing_id` | `string` | Yes | `DWG-` prefix, uppercase ASCII, max 64 chars | Engineering drawing identifier. |
| `drawing_revision` | `string` | Yes | `REV-` prefix, uppercase ASCII, max 64 chars | Drawing revision identifier (for example, `REV-A`, `REV-B`). |
| `cable_id` | `string` | Yes | `CBL-` prefix, uppercase ASCII, max 64 chars | Unique physical cable label identifier. |
| `cable_connector_id` | `string` | Yes | `CON-` prefix, uppercase ASCII, max 64 chars | Connector attached to the cable end (must differ from `receptacle_connector_id`). |
| `cable_connector_type` | `string \| null` | No | `ConnectorType` enum or `null` | Generic connector family (`CIRCULAR`, `RECTANGULAR`, `COAXIAL`, `FIBER_OPTIC`, `TERMINAL_BLOCK`). |
| `receptacle_id` | `string` | Yes | `RCP-` prefix, uppercase ASCII, max 64 chars | Physical receptacle / bulkhead label identifier. |
| `receptacle_connector_id` | `string` | Yes | `CON-` prefix, uppercase ASCII, max 64 chars | Mating connector identifier on the receptacle side. |
| `receptacle_connector_type` | `string \| null` | No | `ConnectorType` enum or `null` | Generic connector family for the receptacle side. |
| `pin_assignments` | `array[PinAssignment]` | Yes | Non-empty (`min_length=1`), no duplicates or conflicts | List of pin-to-pin connections between the cable connector and receptacle connector. |
| `approval_status` | `string` | Yes | `MappingApprovalStatus` enum | Explicit approval state (`APPROVED`, `PENDING`, `DRAFT`, `DEPRECATED`, `REVOKED`). |
| `source` | `MappingSource \| null` | No | Object or `null` | Provenance information (`source_type`, `document_reference`, `page_number`, `notes`). |
| `review_metadata` | `ReviewMetadata \| null` | No | Object or `null` | Human review and extraction confidence metadata (`reviewed_by`, `reviewed_at`, `extraction_confidence`, `review_notes`). |
| `description` | `string \| null` | No | Non-empty if present, max 512 chars | Human-readable summary of the connection. |

## 4. Cable and Receptacle Representation

Cables (`CBL-...`) and receptacles (`RCP-...`) are represented as distinct validated namespaces via `IdentifierType.CABLE` and `IdentifierType.RECEPTACLE` in [server/app/labels.py](file:///f:/harness-verify/server/app/labels.py). Identifiers allow only uppercase ASCII letters (`A-Z`), digits (`0-9`), hyphens (`-`), and underscores (`_`), up to 64 characters, with no leading/trailing/consecutive separators and no silent case or whitespace normalization.

## 5. Connector Representation

Each end of a mapping identifies its connector via `cable_connector_id` and `receptacle_connector_id` (`CON-...`), plus optional `cable_connector_type` and `receptacle_connector_type` values from `ConnectorType`:
- `CIRCULAR`
- `RECTANGULAR`
- `COAXIAL`
- `FIBER_OPTIC`
- `TERMINAL_BLOCK`

A single mapping record enforces that `cable_connector_id` and `receptacle_connector_id` cannot be identical.

## 6. Pin-to-Pin Assignment Representation

Pin relationships are stored in `pin_assignments` as immutable `PinAssignment` objects:

| Field | Type | Required | Description |
|---|---|---|---|
| `cable_pin` | `string` | Yes | Pin designator on the cable connector (for example, `"A1"`, `"14"`, `"PIN-1"`, `"TB_1"`). |
| `receptacle_pin` | `string` | Yes | Pin designator on the receptacle connector (for example, `"B1"`, `"14"`, `"RX1"`). |
| `signal_name` | `string \| null` | No | Optional signal label (for example, `"DEMO_PWR_28V"`). |

Pin designators are validated by `validate_pin_designator` (`PinDesignatorConfig`, max 32 characters by default, no mandatory prefix). Within a `WiringMapping`:
- `pin_assignments` cannot be empty.
- Duplicate `(cable_pin, receptacle_pin)` pairs are rejected.
- Mapping one `cable_pin` to multiple `receptacle_pin`s or multiple `cable_pin`s to one `receptacle_pin` is rejected.

## 7. Drawing and Revision References

Every mapping explicitly records `project_id` (`PRJ-...`), `drawing_id` (`DWG-...`), and `drawing_revision` (`REV-...`). In `wiring_mappings.json`, `CBL-004` illustrates revision progression on `DWG-002`: `MAP-004` (`REV-A`) is `DEPRECATED` and `MAP-005` (`REV-B`) is `APPROVED`.

## 8. Approval Statuses

Only `APPROVED` mappings permit a `MATCH` verification outcome in later verification units:

- `APPROVED`: Reviewed and authorized for verification.
- `PENDING`: Extracted or authored, awaiting QA review (`MAP-007`).
- `DRAFT`: Incomplete or low-confidence candidate (`MAP-008`).
- `DEPRECATED`: Superseded by a newer drawing revision (`MAP-004`).
- `REVOKED`: Explicitly withdrawn by engineering change (`MAP-009`).

## 9. How Future Phase 2 PDF Extraction Populates This Structure

In Phase 2, the PDF extraction pipeline will:
1. Extract drawing metadata (`drawing_id`, `drawing_revision`), cable/receptacle/connector labels, and pin tables from uploaded engineering PDFs.
2. Record provenance in `source` (`source_type: "PDF_EXTRACTION"`, `document_reference`, `page_number`).
3. Record `extraction_confidence` (0.0–1.0) in `review_metadata` and set `approval_status` to `DRAFT` or `PENDING` (never auto-`APPROVED`).
4. Serialize candidate records using `WiringMappingDataset` after schema and conflict checks, allowing human reviewers to approve valid records before verification.

## 10. Complete Illustrative Mapping Example

```json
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
    {
      "cable_pin": "A1",
      "receptacle_pin": "B1",
      "signal_name": "DEMO_PWR_28V"
    },
    {
      "cable_pin": "A2",
      "receptacle_pin": "B2",
      "signal_name": "DEMO_PWR_RTN"
    }
  ],
  "approval_status": "APPROVED",
  "source": {
    "source_type": "MANUAL_DEMO",
    "document_reference": "DEMO-DWG-001-SHT1",
    "page_number": 1,
    "notes": "Fictional primary power harness demonstration mapping."
  },
  "review_metadata": {
    "reviewed_by": "DEMO_LEAD_ENGINEER",
    "reviewed_at": "2026-12-01T09:30:00Z",
    "extraction_confidence": 1.0,
    "review_notes": "Approved for software demonstration only."
  },
  "description": "Primary fictional demonstration power harness (multi-pin circular)."
}
```
