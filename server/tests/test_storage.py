"""Unit and integration tests for server/app/storage.py and samples/wiring_mappings.json."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from app.labels import IdentifierValidationError, MappingApprovalStatus
from app.models import PinAssignment
from app.storage import (
    InvalidMappingFileError,
    JsonMappingRepository,
    MappingFileNotFoundError,
    MappingIntegrityError,
    MappingRepository,
    default_mappings_path,
)


def _mapping_dict(
    *,
    mapping_id: str = "MAP-001",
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
        else [{"cable_pin": "A1", "receptacle_pin": "B1", "signal_name": "DEMO_SIG"}],
        "approval_status": approval_status,
        "source": {
            "source_type": "MANUAL_DEMO",
            "document_reference": "DEMO-TEST-SHEET",
            "page_number": 1,
        },
        "review_metadata": {
            "reviewed_by": "DEMO_TESTER",
            "extraction_confidence": 1.0,
        },
    }


def _dataset_dict(mappings: list[dict[str, object]]) -> dict[str, object]:
    return {
        "dataset_name": "Test Wiring Dataset",
        "schema_version": "1.0.0",
        "is_demonstration_data": True,
        "disclaimer": "Test-only fictional dataset.",
        "mappings": mappings,
    }


def _write_json(directory: Path, filename: str, payload: object) -> Path:
    file_path = directory / filename
    file_path.write_text(json.dumps(payload), encoding="utf-8")
    return file_path


class FileHandlingTests(unittest.TestCase):
    def test_loads_demonstration_dataset_successfully(self) -> None:
        repo = JsonMappingRepository(default_mappings_path())
        self.assertIsInstance(repo, MappingRepository)

        metadata = repo.get_dataset_metadata()
        self.assertTrue(metadata.is_demonstration_data)
        self.assertEqual(metadata.total_mappings, 10)

        all_mappings = repo.get_all()
        self.assertEqual(len(all_mappings), 10)
        statuses = {m.approval_status for m in all_mappings}
        self.assertEqual(
            statuses,
            {
                MappingApprovalStatus.APPROVED,
                MappingApprovalStatus.PENDING,
                MappingApprovalStatus.DRAFT,
                MappingApprovalStatus.DEPRECATED,
                MappingApprovalStatus.REVOKED,
            },
        )

    def test_missing_file_raises_without_exposing_full_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            missing_path = Path(tmp_dir) / "secret_dir_marker" / "missing.json"
            with self.assertRaises(MappingFileNotFoundError) as ctx:
                JsonMappingRepository(missing_path)
            self.assertNotIn("secret_dir_marker", str(ctx.exception))
            self.assertIn("missing.json", str(ctx.exception))

    def test_empty_file_and_malformed_json_and_invalid_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)

            empty_file = tmp / "empty.json"
            empty_file.write_text("   \n\t ", encoding="utf-8")
            with self.assertRaises(InvalidMappingFileError):
                JsonMappingRepository(empty_file)

            bad_json = tmp / "bad.json"
            bad_json.write_text('{"mappings": [', encoding="utf-8")
            with self.assertRaises(InvalidMappingFileError):
                JsonMappingRepository(bad_json)

            list_root = _write_json(tmp, "list_root.json", [_mapping_dict()])
            with self.assertRaises(InvalidMappingFileError):
                JsonMappingRepository(list_root)


class StorageValidationTests(unittest.TestCase):
    def test_valid_single_and_multi_pin_datasets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            path = _write_json(
                tmp,
                "valid.json",
                _dataset_dict(
                    [
                        _mapping_dict(
                            mapping_id="MAP-001",
                            pin_assignments=[
                                {"cable_pin": "1", "receptacle_pin": "1"}
                            ],
                        ),
                        _mapping_dict(
                            mapping_id="MAP-002",
                            cable_id="CBL-002",
                            cable_connector_id="CON-003",
                            receptacle_id="RCP-002",
                            receptacle_connector_id="CON-004",
                            pin_assignments=[
                                {"cable_pin": "A1", "receptacle_pin": "B1"},
                                {"cable_pin": "A2", "receptacle_pin": "B2"},
                            ],
                        ),
                    ]
                ),
            )
            repo = JsonMappingRepository(path)
            self.assertEqual(len(repo.get_all()), 2)
            self.assertEqual(len(repo.get_by_mapping_id("MAP-002").pin_assignments), 2)

    def test_rejects_structurally_invalid_records(self) -> None:
        bad_record_cases = [
            ("missing_cable", lambda d: d.pop("cable_id")),
            ("invalid_identifier", lambda d: d.__setitem__("cable_id", "cbl-001")),
            ("invalid_approval", lambda d: d.__setitem__("approval_status", "YES")),
            ("empty_pins", lambda d: d.__setitem__("pin_assignments", [])),
            (
                "duplicate_pins",
                lambda d: d.__setitem__(
                    "pin_assignments",
                    [
                        {"cable_pin": "A1", "receptacle_pin": "B1"},
                        {"cable_pin": "A1", "receptacle_pin": "B1"},
                    ],
                ),
            ),
            (
                "conflicting_pins",
                lambda d: d.__setitem__(
                    "pin_assignments",
                    [
                        {"cable_pin": "A1", "receptacle_pin": "B1"},
                        {"cable_pin": "A1", "receptacle_pin": "B2"},
                    ],
                ),
            ),
            (
                "same_connector_ids",
                lambda d: d.__setitem__("receptacle_connector_id", "CON-001"),
            ),
        ]

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            for label, mutator in bad_record_cases:
                with self.subTest(case=label):
                    record = _mapping_dict()
                    mutator(record)
                    path = _write_json(tmp, f"{label}.json", _dataset_dict([record]))
                    with self.assertRaises(InvalidMappingFileError):
                        JsonMappingRepository(path)

    def test_rejects_duplicate_mapping_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            path = _write_json(
                tmp,
                "dup_ids.json",
                _dataset_dict(
                    [
                        _mapping_dict(mapping_id="MAP-001", cable_id="CBL-001"),
                        _mapping_dict(
                            mapping_id="MAP-001",
                            cable_id="CBL-002",
                            cable_connector_id="CON-003",
                            receptacle_id="RCP-002",
                            receptacle_connector_id="CON-004",
                        ),
                    ]
                ),
            )
            with self.assertRaises(MappingIntegrityError):
                JsonMappingRepository(path)


class RetrievalAndIntegrityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = JsonMappingRepository(default_mappings_path())

    def test_retrieval_methods_on_demonstration_dataset(self) -> None:
        self.assertEqual(len(self.repo.get_by_project("PRJ-001")), 9)
        self.assertEqual(len(self.repo.get_by_project("PRJ-002")), 1)
        self.assertEqual(self.repo.get_by_project("PRJ-999"), [])

        self.assertEqual(len(self.repo.get_by_drawing("DWG-001")), 3)
        self.assertEqual(
            len(self.repo.get_by_drawing("DWG-002", project_id="PRJ-001")),
            3,
        )
        self.assertEqual(self.repo.get_by_drawing("DWG-999"), [])

        rev_a_dwg2 = self.repo.get_by_drawing_revision("DWG-002", "REV-A")
        self.assertEqual([m.mapping_id for m in rev_a_dwg2], ["MAP-004"])
        rev_b_dwg2 = self.repo.get_by_drawing_revision("DWG-002", "REV-B")
        self.assertEqual([m.mapping_id for m in rev_b_dwg2], ["MAP-005", "MAP-006"])
        self.assertEqual(len(self.repo.get_by_revision("REV-B")), 2)
        self.assertEqual(self.repo.get_by_revision("REV-Z"), [])

        cbl_004_all = self.repo.get_by_cable("CBL-004")
        self.assertEqual([m.mapping_id for m in cbl_004_all], ["MAP-004", "MAP-005"])
        cbl_004_rev_b = self.repo.get_by_cable(
            "CBL-004",
            project_id="PRJ-001",
            drawing_id="DWG-002",
            drawing_revision="REV-B",
        )
        self.assertEqual([m.mapping_id for m in cbl_004_rev_b], ["MAP-005"])
        self.assertEqual(self.repo.get_by_cable("CBL-999"), [])

        map_001 = self.repo.get_by_mapping_id("MAP-001")
        self.assertIsNotNone(map_001)
        assert map_001 is not None
        self.assertEqual(map_001.cable_id, "CBL-001")
        self.assertIsNone(self.repo.get_by_mapping_id("MAP-999"))

    def test_invalid_query_identifiers_raise_validation_error(self) -> None:
        with self.assertRaises(IdentifierValidationError):
            self.repo.get_by_cable("cbl-001")
        with self.assertRaises(IdentifierValidationError):
            self.repo.get_by_mapping_id("BAD-001")

    def test_preserves_semantically_conflicting_records_deterministically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            conflict_a = _mapping_dict(
                mapping_id="MAP-102",
                cable_id="CBL-001",
                receptacle_id="RCP-002",
                cable_connector_id="CON-001",
                receptacle_connector_id="CON-002",
            )
            conflict_b = _mapping_dict(
                mapping_id="MAP-101",
                cable_id="CBL-001",
                receptacle_id="RCP-001",
                cable_connector_id="CON-001",
                receptacle_connector_id="CON-003",
            )
            path = _write_json(
                tmp,
                "conflicts.json",
                _dataset_dict([conflict_a, conflict_b]),
            )
            repo = JsonMappingRepository(path)

            found = repo.get_by_cable(
                "CBL-001",
                project_id="PRJ-001",
                drawing_id="DWG-001",
                drawing_revision="REV-A",
            )
            self.assertEqual([m.mapping_id for m in found], ["MAP-101", "MAP-102"])
            self.assertEqual([m.receptacle_id for m in found], ["RCP-001", "RCP-002"])

    def test_mutating_returned_records_does_not_mutate_repository(self) -> None:
        first_fetch = self.repo.get_by_mapping_id("MAP-001")
        self.assertIsNotNone(first_fetch)
        assert first_fetch is not None
        first_fetch.approval_status = MappingApprovalStatus.REVOKED
        first_fetch.pin_assignments.append(
            PinAssignment(cable_pin="Z9", receptacle_pin="Z9")
        )
        assert first_fetch.source is not None
        first_fetch.source.notes = "TAMPERED"

        all_list = self.repo.get_all()
        all_list.clear()

        second_fetch = self.repo.get_by_mapping_id("MAP-001")
        self.assertIsNotNone(second_fetch)
        assert second_fetch is not None
        self.assertEqual(second_fetch.approval_status, MappingApprovalStatus.APPROVED)
        self.assertEqual(len(second_fetch.pin_assignments), 2)
        assert second_fetch.source is not None
        self.assertNotEqual(second_fetch.source.notes, "TAMPERED")
        self.assertEqual(len(self.repo.get_all()), 10)


if __name__ == "__main__":
    unittest.main()
