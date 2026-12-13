"""Deterministic wiring and connector verification engine.

This module contains the verification business logic and remains independent of
FastAPI, HTTP transport, and concrete storage mechanics (using MappingRepository).
"""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any
import unicodedata

from pydantic import ValidationError

from app.labels import (
    ErrorCode,
    IdentifierType,
    IdentifierValidationError,
    VerificationStatus,
    identifiers_equal,
    pin_designator_comparison_key,
    pin_designators_equal,
    validate_cable_id,
    validate_drawing_id,
    validate_project_id,
)
from app.models import (
    PinAssignment,
    PinComparisonResult,
    PinComparisonStatus,
    VerificationRequest,
    VerificationResponse,
    VerificationScope,
    WiringMapping,
)
from app.storage import MappingRepository

logger = logging.getLogger(__name__)


def _safe_echo_value(raw_value: object, *, fallback: str) -> str:
    """Return a clean string representation for error responses without control chars."""
    if not isinstance(raw_value, str) or raw_value.strip() == "":
        return fallback
    for ch in raw_value:
        if ord(ch) < 0x20 or ord(ch) == 0x7F or unicodedata.category(ch) in {"Cc", "Cf"}:
            return fallback
    return raw_value[:64]


def _is_missing_field(payload: Mapping[str, Any], key: str) -> bool:
    if key not in payload or payload[key] is None:
        return True
    value = payload[key]
    return isinstance(value, str) and value.strip() == ""


def _build_blocked_response(
    request: VerificationRequest,
    *,
    error_code: ErrorCode,
    message: str,
    mapping: WiringMapping | None = None,
    pin_results: list[PinComparisonResult] | None = None,
    scope: VerificationScope | None = None,
) -> VerificationResponse:
    return VerificationResponse(
        status=VerificationStatus.BLOCKED,
        project_id=request.project_id,
        drawing_id=request.drawing_id,
        drawing_revision=request.drawing_revision,
        cable_id=request.cable_id,
        receptacle_id=request.receptacle_id,
        expected_receptacle_id=mapping.receptacle_id if mapping else None,
        expected_cable_connector_id=mapping.cable_connector_id if mapping else None,
        expected_receptacle_connector_id=(
            mapping.receptacle_connector_id if mapping else None
        ),
        expected_pin_assignments=list(mapping.pin_assignments) if mapping else [],
        verification_scope=scope or request.resolved_scope,
        pin_comparison_results=pin_results or [],
        mapping_id=mapping.mapping_id if mapping else None,
        approval_status=mapping.approval_status if mapping else None,
        verification_message=message,
        error_code=error_code,
    )


def _build_mismatch_response(
    request: VerificationRequest,
    *,
    mapping: WiringMapping,
    error_code: ErrorCode,
    message: str,
    pin_results: list[PinComparisonResult] | None = None,
) -> VerificationResponse:
    return VerificationResponse(
        status=VerificationStatus.MISMATCH,
        project_id=request.project_id,
        drawing_id=request.drawing_id,
        drawing_revision=request.drawing_revision,
        cable_id=request.cable_id,
        receptacle_id=request.receptacle_id,
        expected_receptacle_id=mapping.receptacle_id,
        expected_cable_connector_id=mapping.cable_connector_id,
        expected_receptacle_connector_id=mapping.receptacle_connector_id,
        expected_pin_assignments=list(mapping.pin_assignments),
        verification_scope=request.resolved_scope,
        pin_comparison_results=pin_results or [],
        mapping_id=mapping.mapping_id,
        approval_status=mapping.approval_status,
        verification_message=message,
        error_code=error_code,
    )


def _describe_candidate_conflict(candidates: list[WiringMapping]) -> str:
    """Describe why multiple candidate mappings for one cable cannot be resolved safely."""
    mapping_ids = ", ".join(m.mapping_id for m in candidates)
    receptacles = {
        m.receptacle_id for m in candidates
    }
    if len(receptacles) > 1:
        receptacle_list = ", ".join(sorted(receptacles))
        return (
            f"Ambiguous mapping: cable '{candidates[0].cable_id}' maps to multiple "
            f"receptacles ({receptacle_list}) across records [{mapping_ids}]."
        )

    connectors = {
        (m.cable_connector_id, m.receptacle_connector_id) for m in candidates
    }
    if len(connectors) > 1:
        return (
            f"Conflicting connector references across records [{mapping_ids}] "
            f"for cable '{candidates[0].cable_id}'."
        )

    pin_sets = {
        tuple(
            sorted(
                (
                    pin_designator_comparison_key(p.cable_pin),
                    pin_designator_comparison_key(p.receptacle_pin),
                )
                for p in m.pin_assignments
            )
        )
        for m in candidates
    }
    if len(pin_sets) > 1:
        return (
            f"Conflicting pin assignments across records [{mapping_ids}] "
            f"for cable '{candidates[0].cable_id}'."
        )

    return (
        f"Ambiguous duplicate mapping records [{mapping_ids}] exist for "
        f"cable '{candidates[0].cable_id}'."
    )


def _resolve_candidate_mapping(
    repository: MappingRepository,
    request: VerificationRequest,
    all_mappings: list[WiringMapping],
) -> tuple[WiringMapping | None, VerificationResponse | None]:
    """Resolve a single unambiguous, approved mapping according to documented precedence."""
    project_mappings = repository.get_by_project(request.project_id)
    if not project_mappings:
        return None, _build_blocked_response(
            request,
            error_code=ErrorCode.MISSING_MAPPING,
            message=f"No wiring mappings found for project '{request.project_id}'.",
        )

    drawing_mappings = repository.get_by_drawing(
        request.drawing_id,
        project_id=request.project_id,
    )
    if not drawing_mappings:
        return None, _build_blocked_response(
            request,
            error_code=ErrorCode.MISSING_MAPPING,
            message=(
                f"No wiring mappings found for drawing '{request.drawing_id}' "
                f"in project '{request.project_id}'."
            ),
        )

    revision_mappings = repository.get_by_drawing_revision(
        request.drawing_id,
        request.drawing_revision,
        project_id=request.project_id,
    )
    if not revision_mappings:
        available_revisions = sorted({m.drawing_revision for m in drawing_mappings})
        return None, _build_blocked_response(
            request,
            error_code=ErrorCode.REVISION_MISMATCH,
            message=(
                f"Drawing revision '{request.drawing_revision}' does not match "
                f"available revisions for '{request.drawing_id}': "
                f"{', '.join(available_revisions)}."
            ),
        )

    candidates = repository.get_by_cable(
        request.cable_id,
        project_id=request.project_id,
        drawing_id=request.drawing_id,
        drawing_revision=request.drawing_revision,
    )
    if not candidates:
        cable_in_other_revisions = repository.get_by_cable(
            request.cable_id,
            project_id=request.project_id,
            drawing_id=request.drawing_id,
        )
        if cable_in_other_revisions:
            other_revs = sorted({m.drawing_revision for m in cable_in_other_revisions})
            return None, _build_blocked_response(
                request,
                error_code=ErrorCode.REVISION_MISMATCH,
                message=(
                    f"Cable '{request.cable_id}' is not mapped in revision "
                    f"'{request.drawing_revision}'; found in revision(s): "
                    f"{', '.join(other_revs)}."
                ),
            )

        if any(
            identifiers_equal(m.cable_id, request.cable_id, IdentifierType.CABLE)
            for m in all_mappings
        ):
            return None, _build_blocked_response(
                request,
                error_code=ErrorCode.MISSING_MAPPING,
                message=(
                    f"Cable '{request.cable_id}' has no mapping under "
                    f"{request.project_id}/{request.drawing_id}/{request.drawing_revision}."
                ),
            )

        return None, _build_blocked_response(
            request,
            error_code=ErrorCode.UNKNOWN_CABLE_ID,
            message=f"Unknown cable identifier '{request.cable_id}'.",
        )

    if len(candidates) > 1:
        return None, _build_blocked_response(
            request,
            error_code=ErrorCode.AMBIGUOUS_MAPPING,
            message=_describe_candidate_conflict(candidates),
        )

    mapping = candidates[0]
    if not mapping.approval_status.is_approved:
        return None, _build_blocked_response(
            request,
            error_code=ErrorCode.UNAPPROVED_MAPPING,
            message=(
                f"Mapping '{mapping.mapping_id}' is '{mapping.approval_status.value}' "
                f"and is not approved for verification."
            ),
            mapping=mapping,
        )

    return mapping, None


def _verify_receptacle_and_connectors(
    all_mappings: list[WiringMapping],
    mapping: WiringMapping,
    request: VerificationRequest,
) -> VerificationResponse | None:
    """Verify receptacle and optional connector IDs against the approved mapping."""
    if not identifiers_equal(
        request.receptacle_id,
        mapping.receptacle_id,
        IdentifierType.RECEPTACLE,
    ):
        known_receptacle = any(
            identifiers_equal(m.receptacle_id, request.receptacle_id, IdentifierType.RECEPTACLE)
            for m in all_mappings
        )
        if not known_receptacle:
            return _build_blocked_response(
                request,
                error_code=ErrorCode.UNKNOWN_RECEPTACLE_ID,
                message=(
                    f"Unknown receptacle identifier '{request.receptacle_id}'; "
                    f"cannot verify safely."
                ),
                mapping=mapping,
            )
        return _build_mismatch_response(
            request,
            mapping=mapping,
            error_code=ErrorCode.CABLE_RECEPTACLE_MISMATCH,
            message=(
                f"Cable '{request.cable_id}' is mapped to receptacle "
                f"'{mapping.receptacle_id}', not '{request.receptacle_id}'."
            ),
        )

    if request.cable_connector_id is not None and not identifiers_equal(
        request.cable_connector_id,
        mapping.cable_connector_id,
        IdentifierType.CONNECTOR,
    ):
        return _build_mismatch_response(
            request,
            mapping=mapping,
            error_code=ErrorCode.CONNECTOR_MISMATCH,
            message=(
                f"Supplied cable connector '{request.cable_connector_id}' does not match "
                f"expected '{mapping.cable_connector_id}'."
            ),
        )

    if request.receptacle_connector_id is not None and not identifiers_equal(
        request.receptacle_connector_id,
        mapping.receptacle_connector_id,
        IdentifierType.CONNECTOR,
    ):
        return _build_mismatch_response(
            request,
            mapping=mapping,
            error_code=ErrorCode.CONNECTOR_MISMATCH,
            message=(
                f"Supplied receptacle connector '{request.receptacle_connector_id}' "
                f"does not match expected '{mapping.receptacle_connector_id}'."
            ),
        )

    return None


def _verify_single_pin(
    mapping: WiringMapping,
    request: VerificationRequest,
) -> VerificationResponse:
    """Verify one supplied (cable_pin, receptacle_pin) pair against the mapping."""
    assert request.cable_pin is not None and request.receptacle_pin is not None
    expected_by_cable_pin = {
        pin_designator_comparison_key(pin.cable_pin): pin
        for pin in mapping.pin_assignments
    }
    supplied_cable_key = pin_designator_comparison_key(request.cable_pin)
    expected = expected_by_cable_pin.get(supplied_cable_key)

    if expected is None:
        pin_result = PinComparisonResult(
            cable_pin=request.cable_pin,
            receptacle_pin=request.receptacle_pin,
            expected_receptacle_pin=None,
            status=PinComparisonStatus.MISMATCH,
            message=(
                f"Cable pin '{request.cable_pin}' is not defined in mapping "
                f"'{mapping.mapping_id}'."
            ),
        )
        return _build_mismatch_response(
            request,
            mapping=mapping,
            error_code=ErrorCode.PIN_MISMATCH,
            message=pin_result.message,
            pin_results=[pin_result],
        )

    if not pin_designators_equal(request.receptacle_pin, expected.receptacle_pin):
        pin_result = PinComparisonResult(
            cable_pin=request.cable_pin,
            receptacle_pin=request.receptacle_pin,
            expected_receptacle_pin=expected.receptacle_pin,
            status=PinComparisonStatus.MISMATCH,
            message=(
                f"Cable pin '{request.cable_pin}' maps to receptacle pin "
                f"'{expected.receptacle_pin}', not '{request.receptacle_pin}'."
            ),
        )
        return _build_mismatch_response(
            request,
            mapping=mapping,
            error_code=ErrorCode.PIN_MISMATCH,
            message=pin_result.message,
            pin_results=[pin_result],
        )

    total_pins = len(mapping.pin_assignments)
    pin_result = PinComparisonResult(
        cable_pin=expected.cable_pin,
        receptacle_pin=expected.receptacle_pin,
        expected_receptacle_pin=expected.receptacle_pin,
        status=PinComparisonStatus.MATCH,
        message=(
            f"Cable pin '{expected.cable_pin}' matches receptacle pin "
            f"'{expected.receptacle_pin}'."
        ),
    )
    if total_pins == 1:
        summary = (
            f"Single-pin mapping '{mapping.mapping_id}' verified: "
            f"{request.cable_id} ({expected.cable_pin}) -> "
            f"{request.receptacle_id} ({expected.receptacle_pin})."
        )
    else:
        summary = (
            f"Single pin verified for '{mapping.mapping_id}': "
            f"{expected.cable_pin} -> {expected.receptacle_pin} "
            f"(1 of {total_pins} pins checked; full multi-pin mapping not verified)."
        )

    return VerificationResponse(
        status=VerificationStatus.MATCH,
        project_id=request.project_id,
        drawing_id=request.drawing_id,
        drawing_revision=request.drawing_revision,
        cable_id=request.cable_id,
        receptacle_id=request.receptacle_id,
        expected_receptacle_id=mapping.receptacle_id,
        expected_cable_connector_id=mapping.cable_connector_id,
        expected_receptacle_connector_id=mapping.receptacle_connector_id,
        expected_pin_assignments=list(mapping.pin_assignments),
        verified_pin_assignment=expected,
        verification_scope=VerificationScope.SINGLE_PIN,
        pin_comparison_results=[pin_result],
        mapping_id=mapping.mapping_id,
        approval_status=mapping.approval_status,
        verification_message=summary,
        error_code=None,
    )


def _verify_complete_mapping(
    mapping: WiringMapping,
    request: VerificationRequest,
) -> VerificationResponse:
    """Verify that every expected pin assignment matches without missing or extra pins."""
    assert request.pin_assignments is not None
    supplied_by_cable_pin: dict[str, PinAssignment] = {
        pin_designator_comparison_key(pin.cable_pin): pin
        for pin in request.pin_assignments
    }
    expected_by_cable_pin: dict[str, PinAssignment] = {
        pin_designator_comparison_key(pin.cable_pin): pin
        for pin in mapping.pin_assignments
    }

    results: list[PinComparisonResult] = []
    has_mismatch = False
    has_missing = False

    for expected in mapping.pin_assignments:
        key = pin_designator_comparison_key(expected.cable_pin)
        supplied = supplied_by_cable_pin.get(key)
        if supplied is None:
            has_missing = True
            results.append(
                PinComparisonResult(
                    cable_pin=expected.cable_pin,
                    receptacle_pin=None,
                    expected_receptacle_pin=expected.receptacle_pin,
                    status=PinComparisonStatus.MISSING,
                    message=(
                        f"Missing required pin assignment for cable pin "
                        f"'{expected.cable_pin}' (expected '{expected.receptacle_pin}')."
                    ),
                )
            )
        elif pin_designators_equal(supplied.receptacle_pin, expected.receptacle_pin):
            results.append(
                PinComparisonResult(
                    cable_pin=expected.cable_pin,
                    receptacle_pin=supplied.receptacle_pin,
                    expected_receptacle_pin=expected.receptacle_pin,
                    status=PinComparisonStatus.MATCH,
                    message=(
                        f"Cable pin '{expected.cable_pin}' matches receptacle pin "
                        f"'{expected.receptacle_pin}'."
                    ),
                )
            )
        else:
            has_mismatch = True
            results.append(
                PinComparisonResult(
                    cable_pin=expected.cable_pin,
                    receptacle_pin=supplied.receptacle_pin,
                    expected_receptacle_pin=expected.receptacle_pin,
                    status=PinComparisonStatus.MISMATCH,
                    message=(
                        f"Cable pin '{expected.cable_pin}' expected receptacle pin "
                        f"'{expected.receptacle_pin}', got '{supplied.receptacle_pin}'."
                    ),
                )
            )

    for supplied in request.pin_assignments:
        key = pin_designator_comparison_key(supplied.cable_pin)
        if key not in expected_by_cable_pin:
            has_mismatch = True
            results.append(
                PinComparisonResult(
                    cable_pin=supplied.cable_pin,
                    receptacle_pin=supplied.receptacle_pin,
                    expected_receptacle_pin=None,
                    status=PinComparisonStatus.MISMATCH,
                    message=(
                        f"Unexpected cable pin '{supplied.cable_pin}' is not defined "
                        f"in mapping '{mapping.mapping_id}'."
                    ),
                )
            )

    if has_mismatch:
        return _build_mismatch_response(
            request,
            mapping=mapping,
            error_code=ErrorCode.PIN_MISMATCH,
            message=(
                f"Complete mapping verification failed for '{mapping.mapping_id}': "
                f"one or more pin assignments do not match."
            ),
            pin_results=results,
        )

    if has_missing:
        return _build_blocked_response(
            request,
            error_code=ErrorCode.MISSING_PIN_REFERENCE,
            message=(
                f"Complete mapping verification blocked for '{mapping.mapping_id}': "
                f"missing one or more required pin assignments."
            ),
            mapping=mapping,
            pin_results=results,
            scope=VerificationScope.COMPLETE_MAPPING,
        )

    verified_single = (
        mapping.pin_assignments[0] if len(mapping.pin_assignments) == 1 else None
    )
    return VerificationResponse(
        status=VerificationStatus.MATCH,
        project_id=request.project_id,
        drawing_id=request.drawing_id,
        drawing_revision=request.drawing_revision,
        cable_id=request.cable_id,
        receptacle_id=request.receptacle_id,
        expected_receptacle_id=mapping.receptacle_id,
        expected_cable_connector_id=mapping.cable_connector_id,
        expected_receptacle_connector_id=mapping.receptacle_connector_id,
        expected_pin_assignments=list(mapping.pin_assignments),
        verified_pin_assignment=verified_single,
        verification_scope=VerificationScope.COMPLETE_MAPPING,
        pin_comparison_results=results,
        mapping_id=mapping.mapping_id,
        approval_status=mapping.approval_status,
        verification_message=(
            f"Complete mapping verified for '{mapping.mapping_id}': all "
            f"{len(mapping.pin_assignments)} pin assignment(s) match."
        ),
        error_code=None,
    )


def _log_verification_outcome(response: VerificationResponse) -> None:
    logger.info(
        "Verification completed: status=%s error_code=%s project=%s drawing=%s "
        "revision=%s cable=%s receptacle=%s mapping_id=%s",
        response.status.value,
        response.error_code.value if response.error_code else "NONE",
        response.project_id,
        response.drawing_id,
        response.drawing_revision,
        response.cable_id,
        response.receptacle_id,
        response.mapping_id or "NONE",
    )


def verify_connection(
    repository: MappingRepository,
    request: VerificationRequest,
) -> VerificationResponse:
    """Deterministically verify a typed VerificationRequest against MappingRepository."""
    scope = request.resolved_scope
    logger.info(
        "Verification initiated: scope=%s project=%s drawing=%s revision=%s "
        "cable=%s receptacle=%s",
        scope.value,
        request.project_id,
        request.drawing_id,
        request.drawing_revision,
        request.cable_id,
        request.receptacle_id,
    )

    all_mappings = repository.get_all()
    mapping, resolution_block = _resolve_candidate_mapping(
        repository, request, all_mappings
    )
    if resolution_block is not None or mapping is None:
        assert resolution_block is not None
        logger.info(
            "Mapping resolution blocked: error_code=%s cable=%s",
            resolution_block.error_code.value if resolution_block.error_code else "NONE",
            request.cable_id,
        )
        _log_verification_outcome(resolution_block)
        return resolution_block

    logger.info(
        "Mapping resolved: mapping_id=%s status=%s",
        mapping.mapping_id,
        mapping.approval_status.value,
    )

    endpoint_failure = _verify_receptacle_and_connectors(all_mappings, mapping, request)
    if endpoint_failure is not None:
        _log_verification_outcome(endpoint_failure)
        return endpoint_failure

    if scope is VerificationScope.SINGLE_PIN:
        response = _verify_single_pin(mapping, request)
    elif scope is VerificationScope.COMPLETE_MAPPING:
        response = _verify_complete_mapping(mapping, request)
    else:
        response = VerificationResponse(
            status=VerificationStatus.MATCH,
            project_id=request.project_id,
            drawing_id=request.drawing_id,
            drawing_revision=request.drawing_revision,
            cable_id=request.cable_id,
            receptacle_id=request.receptacle_id,
            expected_receptacle_id=mapping.receptacle_id,
            expected_cable_connector_id=mapping.cable_connector_id,
            expected_receptacle_connector_id=mapping.receptacle_connector_id,
            expected_pin_assignments=list(mapping.pin_assignments),
            verification_scope=VerificationScope.CABLE_TO_RECEPTACLE,
            pin_comparison_results=[],
            mapping_id=mapping.mapping_id,
            approval_status=mapping.approval_status,
            verification_message=(
                f"Cable '{request.cable_id}' and receptacle '{request.receptacle_id}' "
                f"match approved mapping '{mapping.mapping_id}' "
                f"(pin-level verification not requested)."
            ),
            error_code=None,
        )

    _log_verification_outcome(response)
    return response


def _classify_validation_error(
    payload: Mapping[str, Any],
    exc: ValidationError,
) -> tuple[ErrorCode, str]:
    """Map Pydantic ValidationError on raw payload to the most specific ErrorCode."""
    for err in exc.errors():
        ctx = err.get("ctx") or {}
        orig = ctx.get("error")
        if isinstance(orig, IdentifierValidationError):
            return orig.error_code, orig.message

    if _is_missing_field(payload, "cable_id"):
        return ErrorCode.MISSING_CABLE_ID, "Mandatory field 'cable_id' is missing or empty."
    if _is_missing_field(payload, "receptacle_id"):
        return (
            ErrorCode.MISSING_RECEPTACLE_ID,
            "Mandatory field 'receptacle_id' is missing or empty.",
        )

    first_err = exc.errors()[0] if exc.errors() else {}
    loc = ".".join(str(part) for part in first_err.get("loc", ())) or "payload"
    msg = str(first_err.get("msg", "Malformed verification request."))

    if "cannot combine" in msg.lower() or "cannot include" in msg.lower():
        return ErrorCode.MALFORMED_REQUEST, msg

    if any(
        token in msg.lower() or token in loc
        for token in ("cable_pin", "receptacle_pin", "pin_assignments")
    ):
        if "duplicate" in msg.lower():
            return ErrorCode.DUPLICATE_PIN_ASSIGNMENT, msg
        if "conflicting" in msg.lower():
            return ErrorCode.CONFLICTING_PIN_ASSIGNMENT, msg
        return ErrorCode.MISSING_PIN_REFERENCE, msg

    return ErrorCode.MALFORMED_REQUEST, f"Invalid verification payload ({loc}): {msg}"


def verify_payload(
    repository: MappingRepository,
    payload: object,
) -> VerificationResponse:
    """Safely validate a raw payload and return BLOCKED on malformed/incomplete inputs."""
    if not isinstance(payload, Mapping):
        response = VerificationResponse(
            status=VerificationStatus.BLOCKED,
            project_id="MISSING",
            drawing_id="MISSING",
            drawing_revision="MISSING",
            cable_id="MISSING",
            receptacle_id="MISSING",
            verification_message="Verification payload must be a JSON object.",
            error_code=ErrorCode.MALFORMED_REQUEST,
        )
        _log_verification_outcome(response)
        return response

    if _is_missing_field(payload, "drawing_revision"):
        if (
            not _is_missing_field(payload, "project_id")
            and not _is_missing_field(payload, "drawing_id")
            and not _is_missing_field(payload, "cable_id")
        ):
            try:
                project_id = validate_project_id(payload["project_id"])
                drawing_id = validate_drawing_id(payload["drawing_id"])
                cable_id = validate_cable_id(payload["cable_id"])
                scoped = repository.get_by_cable(
                    cable_id,
                    project_id=project_id,
                    drawing_id=drawing_id,
                )
                revisions = sorted({m.drawing_revision for m in scoped})
                if len(revisions) > 1:
                    response = VerificationResponse(
                        status=VerificationStatus.BLOCKED,
                        project_id=project_id,
                        drawing_id=drawing_id,
                        drawing_revision="MISSING",
                        cable_id=cable_id,
                        receptacle_id=_safe_echo_value(
                            payload.get("receptacle_id"), fallback="MISSING"
                        ),
                        verification_message=(
                            f"Drawing revision is required; multiple revisions exist for "
                            f"'{cable_id}' on '{drawing_id}': {', '.join(revisions)}."
                        ),
                        error_code=ErrorCode.AMBIGUOUS_MAPPING,
                    )
                    _log_verification_outcome(response)
                    return response
            except IdentifierValidationError:
                pass

    try:
        request = VerificationRequest.model_validate(payload)
    except ValidationError as exc:
        error_code, message = _classify_validation_error(payload, exc)
        response = VerificationResponse(
            status=VerificationStatus.BLOCKED,
            project_id=_safe_echo_value(payload.get("project_id"), fallback="MISSING"),
            drawing_id=_safe_echo_value(payload.get("drawing_id"), fallback="MISSING"),
            drawing_revision=_safe_echo_value(
                payload.get("drawing_revision"), fallback="MISSING"
            ),
            cable_id=_safe_echo_value(payload.get("cable_id"), fallback="MISSING"),
            receptacle_id=_safe_echo_value(
                payload.get("receptacle_id"), fallback="MISSING"
            ),
            verification_message=message,
            error_code=error_code,
        )
        _log_verification_outcome(response)
        return response

    return verify_connection(repository, request)


__all__ = [
    "verify_connection",
    "verify_payload",
]
