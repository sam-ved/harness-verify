"""Pydantic schemas and domain data models for wiring verification.

This module is strictly responsible for schema validation and structured data
representation. Verification business logic and storage/repository operations
belong in dedicated modules.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
import unicodedata

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.labels import (
    ConnectorType,
    ErrorCode,
    IdentifierType,
    MappingApprovalStatus,
    VerificationStatus,
    identifiers_equal,
    pin_designator_comparison_key,
    validate_cable_id,
    validate_connector_id,
    validate_drawing_id,
    validate_drawing_revision,
    validate_mapping_id,
    validate_pin_designator,
    validate_project_id,
    validate_receptacle_id,
    validate_reference_label,
)


def _validate_optional_text(
    value: object,
    *,
    field_name: str,
    max_length: int = 256,
) -> str | None:
    """Validate optional human-readable metadata text without silently altering it."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    if value == "" or value.strip() == "":
        raise ValueError(f"{field_name} must not be empty or whitespace-only when provided.")
    if value != value.strip():
        raise ValueError(f"{field_name} must not have leading or trailing whitespace.")
    for ch in value:
        if ord(ch) < 0x20 or ord(ch) == 0x7F or unicodedata.category(ch) in {"Cc", "Cf"}:
            raise ValueError(f"{field_name} must not contain control characters.")
    if len(value) > max_length:
        raise ValueError(f"{field_name} must not exceed {max_length} characters.")
    return value


def _validate_required_text(
    value: object,
    *,
    field_name: str,
    max_length: int = 256,
) -> str:
    """Validate required human-readable text."""
    validated = _validate_optional_text(value, field_name=field_name, max_length=max_length)
    if validated is None:
        raise ValueError(f"{field_name} is required.")
    return validated


def _validate_pin_assignment_list(assignments: list[PinAssignment]) -> None:
    """Reject empty, duplicate, or conflicting pin-to-pin assignments."""
    if not assignments:
        raise ValueError("pin_assignments must contain at least one pin assignment.")

    seen_pairs: set[tuple[str, str]] = set()
    cable_to_receptacle: dict[str, str] = {}
    receptacle_to_cable: dict[str, str] = {}

    for assignment in assignments:
        cable_key = pin_designator_comparison_key(assignment.cable_pin)
        receptacle_key = pin_designator_comparison_key(assignment.receptacle_pin)
        pair_key = (cable_key, receptacle_key)

        if pair_key in seen_pairs:
            raise ValueError(
                f"Duplicate pin assignment: {assignment.cable_pin} -> "
                f"{assignment.receptacle_pin}."
            )
        seen_pairs.add(pair_key)

        if (
            cable_key in cable_to_receptacle
            and cable_to_receptacle[cable_key] != receptacle_key
        ):
            raise ValueError(
                f"Conflicting pin assignment for cable_pin '{assignment.cable_pin}': "
                f"cannot map to both '{cable_to_receptacle[cable_key]}' and "
                f"'{assignment.receptacle_pin}'."
            )
        cable_to_receptacle[cable_key] = receptacle_key

        if (
            receptacle_key in receptacle_to_cable
            and receptacle_to_cable[receptacle_key] != cable_key
        ):
            raise ValueError(
                f"Conflicting pin assignment for receptacle_pin "
                f"'{assignment.receptacle_pin}': cannot receive both "
                f"'{receptacle_to_cable[receptacle_key]}' and '{assignment.cable_pin}'."
            )
        receptacle_to_cable[receptacle_key] = cable_key


class SourceType(str, Enum):
    """Origin of a wiring mapping record."""

    MANUAL_DEMO = "MANUAL_DEMO"
    ENGINEERING_DRAWING = "ENGINEERING_DRAWING"
    PDF_EXTRACTION = "PDF_EXTRACTION"
    IMPORTED_JSON = "IMPORTED_JSON"


class VerificationScope(str, Enum):
    """Explicit verification depth requested by the caller."""

    CABLE_TO_RECEPTACLE = "CABLE_TO_RECEPTACLE"
    SINGLE_PIN = "SINGLE_PIN"
    COMPLETE_MAPPING = "COMPLETE_MAPPING"


class PinComparisonStatus(str, Enum):
    """Per-pin verification comparison outcome."""

    MATCH = "MATCH"
    MISMATCH = "MISMATCH"
    MISSING = "MISSING"


class PinComparisonResult(BaseModel):
    """Traceable per-pin comparison outcome for single-pin or complete verification."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cable_pin: str
    receptacle_pin: str | None = None
    expected_receptacle_pin: str | None = None
    status: PinComparisonStatus
    message: str

    @field_validator("cable_pin", mode="before")
    @classmethod
    def _check_cable_pin(cls, value: object) -> str:
        return validate_pin_designator(value)

    @field_validator("receptacle_pin", "expected_receptacle_pin", mode="before")
    @classmethod
    def _check_optional_pin(cls, value: object) -> str | None:
        if value is None:
            return None
        return validate_pin_designator(value)

    @field_validator("message", mode="before")
    @classmethod
    def _check_message(cls, value: object) -> str:
        return _validate_required_text(value, field_name="message", max_length=512)


class PinAssignment(BaseModel):
    """Single cable-pin to receptacle-pin relationship within a mapping."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cable_pin: str
    receptacle_pin: str
    signal_name: str | None = None

    @field_validator("cable_pin", "receptacle_pin", mode="before")
    @classmethod
    def _check_pin_designator(cls, value: object) -> str:
        return validate_pin_designator(value)

    @field_validator("signal_name", mode="before")
    @classmethod
    def _check_signal_name(cls, value: object) -> str | None:
        return _validate_optional_text(value, field_name="signal_name", max_length=128)


class MappingSource(BaseModel):
    """Provenance details identifying where a mapping record originated."""

    model_config = ConfigDict(extra="forbid")

    source_type: SourceType = SourceType.MANUAL_DEMO
    document_reference: str | None = None
    page_number: int | None = Field(default=None, ge=1)
    notes: str | None = None

    @field_validator("document_reference", mode="before")
    @classmethod
    def _check_document_reference(cls, value: object) -> str | None:
        return _validate_optional_text(value, field_name="document_reference", max_length=128)

    @field_validator("notes", mode="before")
    @classmethod
    def _check_notes(cls, value: object) -> str | None:
        return _validate_optional_text(value, field_name="notes", max_length=512)


class ReviewMetadata(BaseModel):
    """Human review and extraction metadata associated with a mapping record."""

    model_config = ConfigDict(extra="forbid")

    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    extraction_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    review_notes: str | None = None

    @field_validator("reviewed_by", mode="before")
    @classmethod
    def _check_reviewed_by(cls, value: object) -> str | None:
        return _validate_optional_text(value, field_name="reviewed_by", max_length=128)

    @field_validator("review_notes", mode="before")
    @classmethod
    def _check_review_notes(cls, value: object) -> str | None:
        return _validate_optional_text(value, field_name="review_notes", max_length=512)


class WiringMapping(BaseModel):
    """Approved or candidate wiring mapping between a cable and a receptacle."""

    model_config = ConfigDict(extra="forbid")

    mapping_id: str
    project_id: str
    drawing_id: str
    drawing_revision: str
    cable_id: str
    cable_connector_id: str
    cable_connector_type: ConnectorType | None = None
    receptacle_id: str
    receptacle_connector_id: str
    receptacle_connector_type: ConnectorType | None = None
    pin_assignments: list[PinAssignment] = Field(min_length=1)
    approval_status: MappingApprovalStatus
    source: MappingSource | None = None
    review_metadata: ReviewMetadata | None = None
    description: str | None = None

    @field_validator("mapping_id", mode="before")
    @classmethod
    def _check_mapping_id(cls, value: object) -> str:
        return validate_mapping_id(value)

    @field_validator("project_id", mode="before")
    @classmethod
    def _check_project_id(cls, value: object) -> str:
        return validate_project_id(value)

    @field_validator("drawing_id", mode="before")
    @classmethod
    def _check_drawing_id(cls, value: object) -> str:
        return validate_drawing_id(value)

    @field_validator("drawing_revision", mode="before")
    @classmethod
    def _check_drawing_revision(cls, value: object) -> str:
        return validate_drawing_revision(value)

    @field_validator("cable_id", mode="before")
    @classmethod
    def _check_cable_id(cls, value: object) -> str:
        return validate_cable_id(value)

    @field_validator("cable_connector_id", "receptacle_connector_id", mode="before")
    @classmethod
    def _check_connector_id(cls, value: object) -> str:
        return validate_connector_id(value)

    @field_validator("receptacle_id", mode="before")
    @classmethod
    def _check_receptacle_id(cls, value: object) -> str:
        return validate_receptacle_id(value)

    @field_validator("description", mode="before")
    @classmethod
    def _check_description(cls, value: object) -> str | None:
        return _validate_optional_text(value, field_name="description", max_length=512)

    @model_validator(mode="after")
    def _validate_mapping_consistency(self) -> WiringMapping:
        if identifiers_equal(
            self.cable_connector_id,
            self.receptacle_connector_id,
            IdentifierType.CONNECTOR,
        ):
            raise ValueError(
                "cable_connector_id and receptacle_connector_id cannot be identical."
            )

        _validate_pin_assignment_list(self.pin_assignments)
        return self


class WiringMappingDataset(BaseModel):
    """Schema container for a serialized wiring mapping dataset file."""

    model_config = ConfigDict(extra="forbid")

    dataset_name: str
    schema_version: str
    is_demonstration_data: bool = True
    disclaimer: str
    mappings: list[WiringMapping]

    @field_validator("dataset_name", "schema_version", "disclaimer", mode="before")
    @classmethod
    def _check_required_metadata(cls, value: object, info: object) -> str:
        field_name = getattr(info, "field_name", "field")
        return _validate_required_text(value, field_name=str(field_name), max_length=512)


class VerificationRequest(BaseModel):
    """Input payload for verifying a scanned cable-to-receptacle pairing."""

    model_config = ConfigDict(extra="forbid")

    project_id: str
    drawing_id: str
    drawing_revision: str
    cable_id: str
    receptacle_id: str
    cable_connector_id: str | None = None
    receptacle_connector_id: str | None = None
    cable_pin: str | None = None
    receptacle_pin: str | None = None
    pin_assignments: list[PinAssignment] | None = None
    verification_scope: VerificationScope | None = None
    work_order_ref: str | None = None

    @field_validator("project_id", mode="before")
    @classmethod
    def _check_project_id(cls, value: object) -> str:
        return validate_project_id(value)

    @field_validator("drawing_id", mode="before")
    @classmethod
    def _check_drawing_id(cls, value: object) -> str:
        return validate_drawing_id(value)

    @field_validator("drawing_revision", mode="before")
    @classmethod
    def _check_drawing_revision(cls, value: object) -> str:
        return validate_drawing_revision(value)

    @field_validator("cable_id", mode="before")
    @classmethod
    def _check_cable_id(cls, value: object) -> str:
        return validate_cable_id(value)

    @field_validator("receptacle_id", mode="before")
    @classmethod
    def _check_receptacle_id(cls, value: object) -> str:
        return validate_receptacle_id(value)

    @field_validator("cable_connector_id", "receptacle_connector_id", mode="before")
    @classmethod
    def _check_optional_connector_id(cls, value: object) -> str | None:
        if value is None:
            return None
        return validate_connector_id(value)

    @field_validator("cable_pin", "receptacle_pin", mode="before")
    @classmethod
    def _check_optional_pin(cls, value: object) -> str | None:
        if value is None:
            return None
        return validate_pin_designator(value)

    @field_validator("work_order_ref", mode="before")
    @classmethod
    def _check_optional_work_order_ref(cls, value: object) -> str | None:
        if value is None:
            return None
        return validate_reference_label(value)

    @model_validator(mode="after")
    def _validate_optional_pairings(self) -> VerificationRequest:
        has_cable_pin = self.cable_pin is not None
        has_receptacle_pin = self.receptacle_pin is not None
        has_single_pin_pair = has_cable_pin or has_receptacle_pin

        if has_cable_pin != has_receptacle_pin:
            raise ValueError(
                "Both cable_pin and receptacle_pin must be supplied together "
                "when verifying an individual pin assignment."
            )

        if self.pin_assignments is not None:
            _validate_pin_assignment_list(self.pin_assignments)

        if has_single_pin_pair and self.pin_assignments is not None:
            raise ValueError(
                "Cannot combine cable_pin/receptacle_pin with pin_assignments; "
                "use single-pin fields for SINGLE_PIN or pin_assignments for COMPLETE_MAPPING."
            )

        if self.verification_scope is VerificationScope.CABLE_TO_RECEPTACLE:
            if has_single_pin_pair or self.pin_assignments is not None:
                raise ValueError(
                    "CABLE_TO_RECEPTACLE scope cannot include pin_assignments or "
                    "cable_pin/receptacle_pin fields."
                )
        elif self.verification_scope is VerificationScope.SINGLE_PIN:
            if not (has_cable_pin and has_receptacle_pin):
                raise ValueError(
                    "SINGLE_PIN scope requires both cable_pin and receptacle_pin."
                )
        elif self.verification_scope is VerificationScope.COMPLETE_MAPPING:
            if self.pin_assignments is None:
                raise ValueError(
                    "COMPLETE_MAPPING scope requires a non-empty pin_assignments list."
                )

        if (
            self.cable_connector_id is not None
            and self.receptacle_connector_id is not None
            and identifiers_equal(
                self.cable_connector_id,
                self.receptacle_connector_id,
                IdentifierType.CONNECTOR,
            )
        ):
            raise ValueError(
                "cable_connector_id and receptacle_connector_id cannot be identical."
            )
        return self

    @property
    def resolved_scope(self) -> VerificationScope:
        """Return explicit verification_scope or derive it consistently from inputs."""
        if self.verification_scope is not None:
            return self.verification_scope
        if self.cable_pin is not None and self.receptacle_pin is not None:
            return VerificationScope.SINGLE_PIN
        if self.pin_assignments is not None:
            return VerificationScope.COMPLETE_MAPPING
        return VerificationScope.CABLE_TO_RECEPTACLE


class VerificationResponse(BaseModel):
    """Structured machine-readable outcome returned by verification."""

    model_config = ConfigDict(extra="forbid")

    status: VerificationStatus
    project_id: str
    drawing_id: str
    drawing_revision: str
    cable_id: str
    receptacle_id: str
    expected_receptacle_id: str | None = None
    expected_cable_connector_id: str | None = None
    expected_receptacle_connector_id: str | None = None
    expected_pin_assignments: list[PinAssignment] = Field(default_factory=list)
    verified_pin_assignment: PinAssignment | None = None
    verification_scope: VerificationScope | None = None
    pin_comparison_results: list[PinComparisonResult] = Field(default_factory=list)
    mapping_id: str | None = None
    approval_status: MappingApprovalStatus | None = None
    verification_message: str
    error_code: ErrorCode | None = None
    safety_notice: str = (
        "Identifier match confirms mapping agreement only; "
        "physical mating and electrical continuity are not verified."
    )

    @field_validator("verification_message", mode="before")
    @classmethod
    def _check_verification_message(cls, value: object) -> str:
        return _validate_required_text(
            value, field_name="verification_message", max_length=512
        )

    @model_validator(mode="after")
    def _validate_status_invariants(self) -> VerificationResponse:
        if self.status is VerificationStatus.MATCH:
            if self.error_code is not None:
                raise ValueError("MATCH response must not include an error_code.")
            if self.mapping_id is None or self.expected_receptacle_id is None:
                raise ValueError(
                    "MATCH response must include mapping_id and expected_receptacle_id."
                )
            if self.approval_status is not MappingApprovalStatus.APPROVED:
                raise ValueError("MATCH response requires APPROVED approval_status.")
        else:
            if self.error_code is None:
                raise ValueError(
                    f"{self.status.value} response must include an error_code."
                )
        return self


class MappingListResponse(BaseModel):
    """Structured response for listing wiring mappings."""

    model_config = ConfigDict(extra="forbid")

    total: int = Field(ge=0)
    mappings: list[WiringMapping]


class HealthResponse(BaseModel):
    """Health-check payload for service availability checks."""

    model_config = ConfigDict(extra="forbid")

    status: str
    service: str
    version: str
    mappings_loaded: int = Field(ge=0)


class ApiErrorResponse(BaseModel):
    """Consistent error payload for HTTP error responses."""

    model_config = ConfigDict(extra="forbid")

    error_code: ErrorCode
    message: str
    details: list[dict[str, str]] = Field(default_factory=list)


__all__ = [
    "ApiErrorResponse",
    "HealthResponse",
    "MappingListResponse",
    "MappingSource",
    "PinAssignment",
    "PinComparisonResult",
    "PinComparisonStatus",
    "ReviewMetadata",
    "SourceType",
    "VerificationRequest",
    "VerificationResponse",
    "VerificationScope",
    "WiringMapping",
    "WiringMappingDataset",
]
