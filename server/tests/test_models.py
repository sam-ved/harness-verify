"""Unit tests for server/app/models.py."""

from __future__ import annotations

from datetime import datetime, timezone
import unittest

from pydantic import ValidationError

from app.labels import (
    ConnectorType,
    ErrorCode,
    MappingApprovalStatus,
    VerificationStatus,
)
from app.models import (
    MappingSource,
    PinAssignment,
    PinComparisonResult,
    PinComparisonStatus,
    ReviewMetadata,
    SourceType,
    VerificationRequest,
    VerificationResponse,
    VerificationScope,
    WiringMapping,
    WiringMappingDataset,
)


def _valid_mapping_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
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
            {"cable_pin": "A1", "receptacle_pin": "B1", "signal_name": "PWR_28VDC"}
        ],
        "approval_status": "APPROVED",
        "source": {
            "source_type": "MANUAL_DEMO",
            "document_reference": "DEMO-SHEET-1",
            "page_number": 1,
        },
        "review_metadata": {
            "reviewed_by": "QA_ENGINEER_DEMO",
            "reviewed_at": "2026-12-01T10:00:00Z",
            "extraction_confidence": 1.0,
        },
        "description": "Fictional demonstration single-pin power harness mapping",
    }
    payload.update(overrides)
    return payload


class WiringMappingModelTests(unittest.TestCase):
    def test_valid_single_pin_mapping(self) -> None:
        mapping = WiringMapping.model_validate(_valid_mapping_payload())
        self.assertEqual(mapping.mapping_id, "MAP-001")
        self.assertEqual(mapping.project_id, "PRJ-001")
        self.assertEqual(mapping.drawing_id, "DWG-001")
        self.assertEqual(mapping.drawing_revision, "REV-A")
        self.assertEqual(mapping.cable_id, "CBL-001")
        self.assertEqual(mapping.cable_connector_type, ConnectorType.CIRCULAR)
        self.assertEqual(mapping.approval_status, MappingApprovalStatus.APPROVED)
        self.assertEqual(len(mapping.pin_assignments), 1)
        self.assertEqual(mapping.pin_assignments[0].cable_pin, "A1")
        self.assertEqual(mapping.pin_assignments[0].receptacle_pin, "B1")

    def test_valid_multi_pin_mapping(self) -> None:
        payload = _valid_mapping_payload(
            mapping_id="MAP-002",
            pin_assignments=[
                {"cable_pin": "A1", "receptacle_pin": "B1", "signal_name": "SIG_TX"},
                {"cable_pin": "A2", "receptacle_pin": "B2", "signal_name": "SIG_RX"},
                {"cable_pin": "14", "receptacle_pin": "14", "signal_name": "GND_RET"},
            ],
        )
        mapping = WiringMapping.model_validate(payload)
        self.assertEqual(len(mapping.pin_assignments), 3)
        self.assertEqual(mapping.pin_assignments[2].cable_pin, "14")
        self.assertEqual(mapping.pin_assignments[2].receptacle_pin, "14")

    def test_rejects_missing_required_fields_and_unknown_extra_fields(self) -> None:
        incomplete = _valid_mapping_payload()
        del incomplete["cable_connector_id"]
        with self.assertRaises(ValidationError):
            WiringMapping.model_validate(incomplete)

        with_extra = _valid_mapping_payload(unexpected_field="BAD")
        with self.assertRaises(ValidationError):
            WiringMapping.model_validate(with_extra)

    def test_rejects_empty_pin_assignments(self) -> None:
        payload = _valid_mapping_payload(pin_assignments=[])
        with self.assertRaises(ValidationError):
            WiringMapping.model_validate(payload)

    def test_rejects_invalid_identifier_formats_and_cross_namespaces(self) -> None:
        bad_cases = [
            {"cable_id": "cbl-001"},
            {"cable_id": " CBL-001"},
            {"cable_id": "CBL/001"},
            {"cable_id": "RCP-001"},
            {"receptacle_id": "CBL-001"},
            {"project_id": "PRJ/001"},
            {"mapping_id": "001"},
            {"cable_connector_id": "CON 001"},
        ]
        for override in bad_cases:
            with self.subTest(override=override):
                with self.assertRaises(ValidationError):
                    WiringMapping.model_validate(_valid_mapping_payload(**override))

    def test_rejects_invalid_pin_designators(self) -> None:
        for bad_pin in ("", "   ", "a1", "A/1", "A 1", "A1\n", "-A1", "A--1", "P" * 33):
            with self.subTest(bad_pin=bad_pin):
                with self.assertRaises(ValidationError):
                    PinAssignment(cable_pin=bad_pin, receptacle_pin="B1")

    def test_rejects_duplicate_and_conflicting_pin_assignments(self) -> None:
        duplicate_pins = _valid_mapping_payload(
            pin_assignments=[
                {"cable_pin": "A1", "receptacle_pin": "B1"},
                {"cable_pin": "A1", "receptacle_pin": "B1"},
            ]
        )
        with self.assertRaises(ValidationError):
            WiringMapping.model_validate(duplicate_pins)

        conflicting_cable_pin = _valid_mapping_payload(
            pin_assignments=[
                {"cable_pin": "A1", "receptacle_pin": "B1"},
                {"cable_pin": "A1", "receptacle_pin": "B2"},
            ]
        )
        with self.assertRaises(ValidationError):
            WiringMapping.model_validate(conflicting_cable_pin)

        conflicting_receptacle_pin = _valid_mapping_payload(
            pin_assignments=[
                {"cable_pin": "A1", "receptacle_pin": "B1"},
                {"cable_pin": "A2", "receptacle_pin": "B1"},
            ]
        )
        with self.assertRaises(ValidationError):
            WiringMapping.model_validate(conflicting_receptacle_pin)

    def test_rejects_identical_cable_and_receptacle_connector_ids(self) -> None:
        payload = _valid_mapping_payload(
            cable_connector_id="CON-001",
            receptacle_connector_id="CON-001",
        )
        with self.assertRaises(ValidationError):
            WiringMapping.model_validate(payload)

    def test_rejects_invalid_approval_status_and_invalid_drawing_revision(self) -> None:
        for bad_status in ("approved", "AUTO_APPROVED", "VALID", ""):
            with self.subTest(bad_status=bad_status):
                with self.assertRaises(ValidationError):
                    WiringMapping.model_validate(
                        _valid_mapping_payload(approval_status=bad_status)
                    )

        for bad_rev in ("A", "rev-A", "REV/A", ""):
            with self.subTest(bad_rev=bad_rev):
                with self.assertRaises(ValidationError):
                    WiringMapping.model_validate(
                        _valid_mapping_payload(drawing_revision=bad_rev)
                    )

        valid_rev = WiringMapping.model_validate(
            _valid_mapping_payload(drawing_revision="REV-B2")
        )
        self.assertEqual(valid_rev.drawing_revision, "REV-B2")

    def test_serialization_and_deserialization_roundtrip(self) -> None:
        mapping = WiringMapping(
            mapping_id="MAP-010",
            project_id="PRJ-001",
            drawing_id="DWG-002",
            drawing_revision="REV-A",
            cable_id="CBL-010",
            cable_connector_id="CON-010",
            cable_connector_type=ConnectorType.RECTANGULAR,
            receptacle_id="RCP-010",
            receptacle_connector_id="CON-020",
            receptacle_connector_type=ConnectorType.RECTANGULAR,
            pin_assignments=[
                PinAssignment(cable_pin="1", receptacle_pin="1", signal_name="BUS_A"),
                PinAssignment(cable_pin="2", receptacle_pin="2", signal_name="BUS_B"),
            ],
            approval_status=MappingApprovalStatus.PENDING,
            source=MappingSource(
                source_type=SourceType.ENGINEERING_DRAWING,
                document_reference="DWG-002-SHEET-1",
                page_number=2,
            ),
            review_metadata=ReviewMetadata(
                reviewed_by="DEMO_REVIEWER",
                reviewed_at=datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc),
                extraction_confidence=0.95,
            ),
        )
        dataset = WiringMappingDataset(
            dataset_name="Fictional Demo Harness Dataset",
            schema_version="1.0.0",
            is_demonstration_data=True,
            disclaimer="Fictional demonstration data only; not for aircraft use.",
            mappings=[mapping],
        )

        json_payload = dataset.model_dump_json()
        restored = WiringMappingDataset.model_validate_json(json_payload)
        self.assertEqual(restored, dataset)
        self.assertEqual(restored.mappings[0].pin_assignments[0].cable_pin, "1")


class VerificationSchemaTests(unittest.TestCase):
    def test_valid_verification_request_with_and_without_optional_fields(self) -> None:
        minimal = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
        )
        self.assertIsNone(minimal.cable_pin)
        self.assertIsNone(minimal.receptacle_pin)

        detailed = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
            cable_connector_id="CON-001",
            receptacle_connector_id="CON-002",
            cable_pin="A1",
            receptacle_pin="B1",
            work_order_ref="WO-2026-001",
        )
        self.assertEqual(detailed.work_order_ref, "WO-2026-001")

    def test_verification_request_rejects_partial_pin_pair_and_missing_required(self) -> None:
        with self.assertRaises(ValidationError):
            VerificationRequest(
                project_id="PRJ-001",
                drawing_id="DWG-001",
                drawing_revision="REV-A",
                cable_id="CBL-001",
                receptacle_id="RCP-001",
                cable_pin="A1",
            )

        with self.assertRaises(ValidationError):
            VerificationRequest(
                project_id="PRJ-001",
                drawing_id="DWG-001",
                drawing_revision="REV-A",
                cable_id="CBL-001",
                receptacle_id="RCP-001",
                receptacle_pin="B1",
            )

        with self.assertRaises(ValidationError):
            VerificationRequest.model_validate(
                {
                    "project_id": "PRJ-001",
                    "drawing_id": "DWG-001",
                    "cable_id": "CBL-001",
                    "receptacle_id": "RCP-001",
                }
            )

    def test_verification_response_enforces_status_and_error_code_invariants(self) -> None:
        valid_match = VerificationResponse(
            status=VerificationStatus.MATCH,
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
            expected_receptacle_id="RCP-001",
            mapping_id="MAP-001",
            approval_status=MappingApprovalStatus.APPROVED,
            verification_message="Scanned cable and receptacle match approved mapping.",
        )
        self.assertIsNone(valid_match.error_code)

        with self.assertRaises(ValidationError):
            VerificationResponse(
                status=VerificationStatus.MATCH,
                project_id="PRJ-001",
                drawing_id="DWG-001",
                drawing_revision="REV-A",
                cable_id="CBL-001",
                receptacle_id="RCP-001",
                expected_receptacle_id="RCP-001",
                mapping_id="MAP-001",
                approval_status=MappingApprovalStatus.APPROVED,
                verification_message="Invalid match with error code.",
                error_code=ErrorCode.AMBIGUOUS_MAPPING,
            )

        with self.assertRaises(ValidationError):
            VerificationResponse(
                status=VerificationStatus.BLOCKED,
                project_id="PRJ-001",
                drawing_id="DWG-001",
                drawing_revision="REV-A",
                cable_id="CBL-001",
                receptacle_id="RCP-001",
                verification_message="Blocked without error code.",
            )

    def test_verification_scope_derivation_and_contradictory_inputs(self) -> None:
        cable_only = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
        )
        self.assertEqual(cable_only.resolved_scope, VerificationScope.CABLE_TO_RECEPTACLE)

        single_pin = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
            cable_pin="A1",
            receptacle_pin="B1",
        )
        self.assertEqual(single_pin.resolved_scope, VerificationScope.SINGLE_PIN)

        complete = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
            pin_assignments=[
                PinAssignment(cable_pin="A1", receptacle_pin="B1"),
                PinAssignment(cable_pin="A2", receptacle_pin="B2"),
            ],
        )
        self.assertEqual(complete.resolved_scope, VerificationScope.COMPLETE_MAPPING)

        contradictory_payloads = [
            {
                "verification_scope": "CABLE_TO_RECEPTACLE",
                "cable_pin": "A1",
                "receptacle_pin": "B1",
            },
            {
                "verification_scope": "CABLE_TO_RECEPTACLE",
                "pin_assignments": [{"cable_pin": "A1", "receptacle_pin": "B1"}],
            },
            {
                "verification_scope": "SINGLE_PIN",
            },
            {
                "verification_scope": "COMPLETE_MAPPING",
            },
            {
                "verification_scope": "COMPLETE_MAPPING",
                "cable_pin": "A1",
                "receptacle_pin": "B1",
            },
            {
                "pin_assignments": [],
            },
            {
                "pin_assignments": [
                    {"cable_pin": "A1", "receptacle_pin": "B1"},
                    {"cable_pin": "A1", "receptacle_pin": "B1"},
                ],
            },
            {
                "pin_assignments": [
                    {"cable_pin": "A1", "receptacle_pin": "B1"},
                    {"cable_pin": "A1", "receptacle_pin": "B2"},
                ],
            },
            {
                "cable_pin": "A1",
                "receptacle_pin": "B1",
                "pin_assignments": [{"cable_pin": "A1", "receptacle_pin": "B1"}],
            },
        ]
        base = {
            "project_id": "PRJ-001",
            "drawing_id": "DWG-001",
            "drawing_revision": "REV-A",
            "cable_id": "CBL-001",
            "receptacle_id": "RCP-001",
        }
        for extra in contradictory_payloads:
            with self.subTest(extra=extra):
                with self.assertRaises(ValidationError):
                    VerificationRequest.model_validate({**base, **extra})

    def test_verification_response_with_pin_comparison_results_roundtrip(self) -> None:
        response = VerificationResponse(
            status=VerificationStatus.MATCH,
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
            expected_receptacle_id="RCP-001",
            mapping_id="MAP-001",
            approval_status=MappingApprovalStatus.APPROVED,
            verification_scope=VerificationScope.COMPLETE_MAPPING,
            pin_comparison_results=[
                PinComparisonResult(
                    cable_pin="A1",
                    receptacle_pin="B1",
                    expected_receptacle_pin="B1",
                    status=PinComparisonStatus.MATCH,
                    message="Cable pin A1 matches receptacle pin B1.",
                )
            ],
            verification_message="Complete pin mapping verified.",
        )
        restored = VerificationResponse.model_validate_json(response.model_dump_json())
        self.assertEqual(restored, response)


if __name__ == "__main__":
    unittest.main()
