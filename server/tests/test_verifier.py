"""Unit and integration tests for server/app/verifier.py."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from app.labels import ErrorCode, MappingApprovalStatus, VerificationStatus
from app.models import (
    PinAssignment,
    PinComparisonStatus,
    VerificationRequest,
    VerificationScope,
)
from app.storage import JsonMappingRepository, default_mappings_path
from app.verifier import verify_connection, verify_payload


def _mapping_record(
    *,
    mapping_id: str,
    project_id: str = "PRJ-001",
    drawing_id: str = "DWG-001",
    drawing_revision: str = "REV-A",
    cable_id: str = "CBL-001",
    cable_connector_id: str = "CON-001",
    receptacle_id: str = "RCP-001",
    receptacle_connector_id: str = "CON-002",
    pin_assignments: list[dict[str, str]] | None = None,
    approval_status: str = "APPROVED",
) -> dict[str, object]:
    return {
        "mapping_id": mapping_id,
        "project_id": project_id,
        "drawing_id": drawing_id,
        "drawing_revision": drawing_revision,
        "cable_id": cable_id,
        "cable_connector_id": cable_connector_id,
        "cable_connector_type": "CIRCULAR",
        "receptacle_id": receptacle_id,
        "receptacle_connector_id": receptacle_connector_id,
        "receptacle_connector_type": "CIRCULAR",
        "pin_assignments": pin_assignments
        if pin_assignments is not None
        else [
            {"cable_pin": "A1", "receptacle_pin": "B1", "signal_name": "SIG_1"},
            {"cable_pin": "A2", "receptacle_pin": "B2", "signal_name": "SIG_2"},
        ],
        "approval_status": approval_status,
    }


def _repo_from_records(
    tmp_dir: str,
    records: list[dict[str, object]],
) -> JsonMappingRepository:
    path = Path(tmp_dir) / "fixture.json"
    payload = {
        "dataset_name": "Verifier Fixture Dataset",
        "schema_version": "1.0.0",
        "is_demonstration_data": True,
        "disclaimer": "Fixture data for verifier tests.",
        "mappings": records,
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return JsonMappingRepository(path)


class VerifierPositiveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = JsonMappingRepository(default_mappings_path())

    def test_cable_to_receptacle_and_connector_match(self) -> None:
        request = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
            cable_connector_id="CON-001",
            receptacle_connector_id="CON-002",
        )
        result = verify_connection(self.repo, request)
        self.assertEqual(result.status, VerificationStatus.MATCH)
        self.assertIsNone(result.error_code)
        self.assertEqual(result.verification_scope, VerificationScope.CABLE_TO_RECEPTACLE)
        self.assertEqual(result.mapping_id, "MAP-001")
        self.assertEqual(result.approval_status, MappingApprovalStatus.APPROVED)
        self.assertEqual(result.pin_comparison_results, [])
        self.assertIn("not requested", result.verification_message)

    def test_single_pin_verification_on_single_and_multi_pin_mappings(self) -> None:
        single_pin_mapping_req = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-002",
            receptacle_id="RCP-002",
            cable_pin="1",
            receptacle_pin="1",
        )
        res1 = verify_connection(self.repo, single_pin_mapping_req)
        self.assertEqual(res1.status, VerificationStatus.MATCH)
        self.assertIsNone(res1.error_code)
        self.assertEqual(res1.verification_scope, VerificationScope.SINGLE_PIN)
        self.assertEqual(len(res1.pin_comparison_results), 1)
        self.assertEqual(res1.pin_comparison_results[0].status, PinComparisonStatus.MATCH)

        multi_pin_single_req = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
            cable_pin="A1",
            receptacle_pin="B1",
        )
        res2 = verify_connection(self.repo, multi_pin_single_req)
        self.assertEqual(res2.status, VerificationStatus.MATCH)
        self.assertEqual(res2.verification_scope, VerificationScope.SINGLE_PIN)
        self.assertIn("1 of 2", res2.verification_message)
        self.assertIn("full multi-pin mapping not verified", res2.verification_message)

    def test_complete_multi_pin_mapping_verification(self) -> None:
        request = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
            cable_connector_id="CON-001",
            receptacle_connector_id="CON-002",
            pin_assignments=[
                PinAssignment(cable_pin="A2", receptacle_pin="B2"),
                PinAssignment(cable_pin="A1", receptacle_pin="B1"),
            ],
        )
        result = verify_connection(self.repo, request)
        self.assertEqual(result.status, VerificationStatus.MATCH)
        self.assertIsNone(result.error_code)
        self.assertEqual(result.verification_scope, VerificationScope.COMPLETE_MAPPING)
        self.assertEqual(len(result.pin_comparison_results), 2)
        self.assertTrue(
            all(r.status is PinComparisonStatus.MATCH for r in result.pin_comparison_results)
        )


class VerifierMismatchAndPinTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = JsonMappingRepository(default_mappings_path())

    def test_wrong_cable_or_receptacle_returns_mismatch(self) -> None:
        wrong_receptacle = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-002",
        )
        res1 = verify_connection(self.repo, wrong_receptacle)
        self.assertEqual(res1.status, VerificationStatus.MISMATCH)
        self.assertEqual(res1.error_code, ErrorCode.CABLE_RECEPTACLE_MISMATCH)
        self.assertEqual(res1.expected_receptacle_id, "RCP-001")

        wrong_cable = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-002",
            receptacle_id="RCP-001",
        )
        res2 = verify_connection(self.repo, wrong_cable)
        self.assertEqual(res2.status, VerificationStatus.MISMATCH)
        self.assertEqual(res2.error_code, ErrorCode.CABLE_RECEPTACLE_MISMATCH)
        self.assertEqual(res2.expected_receptacle_id, "RCP-002")

    def test_wrong_connector_ids_return_mismatch(self) -> None:
        wrong_cable_con = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
            cable_connector_id="CON-003",
        )
        res1 = verify_connection(self.repo, wrong_cable_con)
        self.assertEqual(res1.status, VerificationStatus.MISMATCH)
        self.assertEqual(res1.error_code, ErrorCode.CONNECTOR_MISMATCH)

        wrong_rec_con = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
            receptacle_connector_id="CON-004",
        )
        res2 = verify_connection(self.repo, wrong_rec_con)
        self.assertEqual(res2.status, VerificationStatus.MISMATCH)
        self.assertEqual(res2.error_code, ErrorCode.CONNECTOR_MISMATCH)

    def test_single_pin_mismatches(self) -> None:
        wrong_cable_pin = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
            cable_pin="Z9",
            receptacle_pin="B1",
        )
        res1 = verify_connection(self.repo, wrong_cable_pin)
        self.assertEqual(res1.status, VerificationStatus.MISMATCH)
        self.assertEqual(res1.error_code, ErrorCode.PIN_MISMATCH)
        self.assertEqual(res1.pin_comparison_results[0].status, PinComparisonStatus.MISMATCH)

        wrong_rec_pin = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
            cable_pin="A1",
            receptacle_pin="B2",
        )
        res2 = verify_connection(self.repo, wrong_rec_pin)
        self.assertEqual(res2.status, VerificationStatus.MISMATCH)
        self.assertEqual(res2.error_code, ErrorCode.PIN_MISMATCH)
        self.assertEqual(res2.pin_comparison_results[0].expected_receptacle_pin, "B1")

    def test_complete_mapping_rejects_partial_and_incorrect_pin_sets(self) -> None:
        partial_req = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
            verification_scope=VerificationScope.COMPLETE_MAPPING,
            pin_assignments=[PinAssignment(cable_pin="A1", receptacle_pin="B1")],
        )
        partial_res = verify_connection(self.repo, partial_req)
        self.assertEqual(partial_res.status, VerificationStatus.BLOCKED)
        self.assertEqual(partial_res.error_code, ErrorCode.MISSING_PIN_REFERENCE)
        self.assertEqual(
            [r.status for r in partial_res.pin_comparison_results],
            [PinComparisonStatus.MATCH, PinComparisonStatus.MISSING],
        )

        swapped_req = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
            pin_assignments=[
                PinAssignment(cable_pin="A1", receptacle_pin="B2"),
                PinAssignment(cable_pin="A2", receptacle_pin="B1"),
            ],
        )
        swapped_res = verify_connection(self.repo, swapped_req)
        self.assertEqual(swapped_res.status, VerificationStatus.MISMATCH)
        self.assertEqual(swapped_res.error_code, ErrorCode.PIN_MISMATCH)
        self.assertEqual(
            [r.status for r in swapped_res.pin_comparison_results],
            [PinComparisonStatus.MISMATCH, PinComparisonStatus.MISMATCH],
        )

        extra_pin_req = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-001",
            drawing_revision="REV-A",
            cable_id="CBL-001",
            receptacle_id="RCP-001",
            pin_assignments=[
                PinAssignment(cable_pin="A1", receptacle_pin="B1"),
                PinAssignment(cable_pin="A2", receptacle_pin="B2"),
                PinAssignment(cable_pin="A3", receptacle_pin="B3"),
            ],
        )
        extra_res = verify_connection(self.repo, extra_pin_req)
        self.assertEqual(extra_res.status, VerificationStatus.MISMATCH)
        self.assertEqual(extra_res.error_code, ErrorCode.PIN_MISMATCH)
        self.assertEqual(len(extra_res.pin_comparison_results), 3)
        self.assertEqual(extra_res.pin_comparison_results[2].status, PinComparisonStatus.MISMATCH)


class VerifierBlockingAndAmbiguityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = JsonMappingRepository(default_mappings_path())

    def test_unknown_scope_and_unknown_identifiers_block(self) -> None:
        cases = [
            (
                "unknown_project",
                {"project_id": "PRJ-999"},
                ErrorCode.MISSING_MAPPING,
            ),
            (
                "unknown_drawing",
                {"drawing_id": "DWG-999"},
                ErrorCode.MISSING_MAPPING,
            ),
            (
                "unknown_revision",
                {"drawing_revision": "REV-Z"},
                ErrorCode.REVISION_MISMATCH,
            ),
            (
                "cable_in_other_revision",
                {"drawing_id": "DWG-002", "drawing_revision": "REV-A", "cable_id": "CBL-005"},
                ErrorCode.REVISION_MISMATCH,
            ),
            (
                "unknown_cable",
                {"cable_id": "CBL-999"},
                ErrorCode.UNKNOWN_CABLE_ID,
            ),
            (
                "unknown_receptacle",
                {"receptacle_id": "RCP-999"},
                ErrorCode.UNKNOWN_RECEPTACLE_ID,
            ),
        ]
        base = {
            "project_id": "PRJ-001",
            "drawing_id": "DWG-001",
            "drawing_revision": "REV-A",
            "cable_id": "CBL-001",
            "receptacle_id": "RCP-001",
        }
        for label, overrides, expected_code in cases:
            with self.subTest(case=label):
                req = VerificationRequest.model_validate({**base, **overrides})
                res = verify_connection(self.repo, req)
                self.assertEqual(res.status, VerificationStatus.BLOCKED)
                self.assertEqual(res.error_code, expected_code)

    def test_unapproved_mappings_never_return_match(self) -> None:
        unapproved_cases = [
            ("DEPRECATED", "DWG-002", "REV-A", "CBL-004", "RCP-004"),
            ("PENDING", "DWG-003", "REV-A", "CBL-006", "RCP-007"),
            ("DRAFT", "DWG-003", "REV-A", "CBL-007", "RCP-008"),
            ("REVOKED", "DWG-003", "REV-A", "CBL-008", "RCP-009"),
        ]
        for expected_status, dwg, rev, cable, rec in unapproved_cases:
            with self.subTest(status=expected_status):
                req = VerificationRequest(
                    project_id="PRJ-001",
                    drawing_id=dwg,
                    drawing_revision=rev,
                    cable_id=cable,
                    receptacle_id=rec,
                )
                res = verify_connection(self.repo, req)
                self.assertEqual(res.status, VerificationStatus.BLOCKED)
                self.assertEqual(res.error_code, ErrorCode.UNAPPROVED_MAPPING)
                assert res.approval_status is not None
                self.assertEqual(res.approval_status.value, expected_status)

    def test_ambiguous_and_conflicting_mappings_always_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_multi_rec = _repo_from_records(
                tmp_dir,
                [
                    _mapping_record(mapping_id="MAP-101", receptacle_id="RCP-001"),
                    _mapping_record(
                        mapping_id="MAP-102",
                        receptacle_id="RCP-002",
                        receptacle_connector_id="CON-003",
                    ),
                ],
            )
            req = VerificationRequest(
                project_id="PRJ-001",
                drawing_id="DWG-001",
                drawing_revision="REV-A",
                cable_id="CBL-001",
                receptacle_id="RCP-001",
            )
            res = verify_connection(repo_multi_rec, req)
            self.assertEqual(res.status, VerificationStatus.BLOCKED)
            self.assertEqual(res.error_code, ErrorCode.AMBIGUOUS_MAPPING)

        with tempfile.TemporaryDirectory() as tmp_dir:
            repo_dup = _repo_from_records(
                tmp_dir,
                [
                    _mapping_record(mapping_id="MAP-201"),
                    _mapping_record(mapping_id="MAP-202"),
                ],
            )
            res_dup = verify_connection(repo_dup, req)
            self.assertEqual(res_dup.status, VerificationStatus.BLOCKED)
            self.assertEqual(res_dup.error_code, ErrorCode.AMBIGUOUS_MAPPING)

    def test_precedence_and_determinism(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo = _repo_from_records(
                tmp_dir,
                [
                    _mapping_record(
                        mapping_id="MAP-301",
                        approval_status="PENDING",
                        receptacle_id="RCP-001",
                    ),
                    _mapping_record(
                        mapping_id="MAP-302",
                        approval_status="APPROVED",
                        receptacle_id="RCP-002",
                        receptacle_connector_id="CON-004",
                    ),
                ],
            )
            req = VerificationRequest(
                project_id="PRJ-001",
                drawing_id="DWG-001",
                drawing_revision="REV-A",
                cable_id="CBL-001",
                receptacle_id="RCP-002",
            )
            res1 = verify_connection(repo, req)
            res2 = verify_connection(repo, req)
            self.assertEqual(res1, res2)
            self.assertEqual(res1.status, VerificationStatus.BLOCKED)
            self.assertEqual(res1.error_code, ErrorCode.AMBIGUOUS_MAPPING)

        # Unapproved mapping beats receptacle mismatch when mapping is unique.
        pending_wrong_rec = VerificationRequest(
            project_id="PRJ-001",
            drawing_id="DWG-003",
            drawing_revision="REV-A",
            cable_id="CBL-006",
            receptacle_id="RCP-001",
        )
        res_pending = verify_connection(self.repo, pending_wrong_rec)
        self.assertEqual(res_pending.status, VerificationStatus.BLOCKED)
        self.assertEqual(res_pending.error_code, ErrorCode.UNAPPROVED_MAPPING)


class SafePayloadEntryPointTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = JsonMappingRepository(default_mappings_path())

    def test_verify_payload_delegates_valid_requests(self) -> None:
        res = verify_payload(
            self.repo,
            {
                "project_id": "PRJ-001",
                "drawing_id": "DWG-001",
                "drawing_revision": "REV-A",
                "cable_id": "CBL-001",
                "receptacle_id": "RCP-001",
            },
        )
        self.assertEqual(res.status, VerificationStatus.MATCH)
        self.assertIsNone(res.error_code)

    def test_verify_payload_blocks_malformed_and_missing_context(self) -> None:
        non_dict = verify_payload(self.repo, ["not", "a", "dict"])
        self.assertEqual(non_dict.status, VerificationStatus.BLOCKED)
        self.assertEqual(non_dict.error_code, ErrorCode.MALFORMED_REQUEST)

        missing_cable = verify_payload(
            self.repo,
            {
                "project_id": "PRJ-001",
                "drawing_id": "DWG-001",
                "drawing_revision": "REV-A",
                "receptacle_id": "RCP-001",
            },
        )
        self.assertEqual(missing_cable.status, VerificationStatus.BLOCKED)
        self.assertEqual(missing_cable.error_code, ErrorCode.MISSING_CABLE_ID)

        missing_rec = verify_payload(
            self.repo,
            {
                "project_id": "PRJ-001",
                "drawing_id": "DWG-001",
                "drawing_revision": "REV-A",
                "cable_id": "CBL-001",
            },
        )
        self.assertEqual(missing_rec.status, VerificationStatus.BLOCKED)
        self.assertEqual(missing_rec.error_code, ErrorCode.MISSING_RECEPTACLE_ID)

        bad_case = verify_payload(
            self.repo,
            {
                "project_id": "PRJ-001",
                "drawing_id": "DWG-001",
                "drawing_revision": "REV-A",
                "cable_id": "cbl-001",
                "receptacle_id": "RCP-001",
            },
        )
        self.assertEqual(bad_case.status, VerificationStatus.BLOCKED)
        self.assertEqual(bad_case.error_code, ErrorCode.INVALID_IDENTIFIER_CASE)

        partial_pin = verify_payload(
            self.repo,
            {
                "project_id": "PRJ-001",
                "drawing_id": "DWG-001",
                "drawing_revision": "REV-A",
                "cable_id": "CBL-001",
                "receptacle_id": "RCP-001",
                "cable_pin": "A1",
            },
        )
        self.assertEqual(partial_pin.status, VerificationStatus.BLOCKED)
        self.assertEqual(partial_pin.error_code, ErrorCode.MISSING_PIN_REFERENCE)

        contradictory_scope = verify_payload(
            self.repo,
            {
                "project_id": "PRJ-001",
                "drawing_id": "DWG-001",
                "drawing_revision": "REV-A",
                "cable_id": "CBL-001",
                "receptacle_id": "RCP-001",
                "verification_scope": "CABLE_TO_RECEPTACLE",
                "cable_pin": "A1",
                "receptacle_pin": "B1",
            },
        )
        self.assertEqual(contradictory_scope.status, VerificationStatus.BLOCKED)
        self.assertEqual(contradictory_scope.error_code, ErrorCode.MALFORMED_REQUEST)

    def test_verify_payload_blocks_missing_revision_with_multiple_revisions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            repo = _repo_from_records(
                tmp_dir,
                [
                    _mapping_record(mapping_id="MAP-401", drawing_revision="REV-A"),
                    _mapping_record(mapping_id="MAP-402", drawing_revision="REV-B"),
                ],
            )
            res = verify_payload(
                repo,
                {
                    "project_id": "PRJ-001",
                    "drawing_id": "DWG-001",
                    "cable_id": "CBL-001",
                    "receptacle_id": "RCP-001",
                },
            )
            self.assertEqual(res.status, VerificationStatus.BLOCKED)
            self.assertEqual(res.error_code, ErrorCode.AMBIGUOUS_MAPPING)

        missing_rev_single = verify_payload(
            self.repo,
            {
                "project_id": "PRJ-001",
                "drawing_id": "DWG-001",
                "cable_id": "CBL-001",
                "receptacle_id": "RCP-001",
            },
        )
        self.assertEqual(missing_rev_single.status, VerificationStatus.BLOCKED)
        self.assertEqual(missing_rev_single.error_code, ErrorCode.MALFORMED_REQUEST)


if __name__ == "__main__":
    unittest.main()
