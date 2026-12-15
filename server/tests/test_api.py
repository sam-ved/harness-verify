"""API integration tests for server/app/main.py using FastAPI TestClient."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from app.labels import ErrorCode, VerificationStatus
from app.main import AppConfig, create_app, get_repository, get_verifier
from app.models import PinComparisonStatus, VerificationScope
from app.storage import MappingIntegrityError, default_mappings_path


def _sample_conflict_dataset(tmp_dir: str) -> Path:
    path = Path(tmp_dir) / "ambiguous.json"
    record_base = {
        "project_id": "PRJ-001",
        "drawing_id": "DWG-001",
        "drawing_revision": "REV-A",
        "cable_id": "CBL-001",
        "cable_connector_id": "CON-001",
        "cable_connector_type": "CIRCULAR",
        "pin_assignments": [{"cable_pin": "A1", "receptacle_pin": "B1"}],
        "approval_status": "APPROVED",
    }
    payload = {
        "dataset_name": "Ambiguous Test Dataset",
        "schema_version": "1.0.0",
        "is_demonstration_data": True,
        "disclaimer": "Test-only fixture.",
        "mappings": [
            {
                **record_base,
                "mapping_id": "MAP-901",
                "receptacle_id": "RCP-001",
                "receptacle_connector_id": "CON-002",
            },
            {
                **record_base,
                "mapping_id": "MAP-902",
                "receptacle_id": "RCP-002",
                "receptacle_connector_id": "CON-003",
            },
        ],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class HealthAndOpenApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = create_app(config=AppConfig(mappings_path=default_mappings_path()))
        self.client = TestClient(self.app)

    def test_health_liveness_and_readiness_with_valid_dataset(self) -> None:
        live = self.client.get("/health")
        self.assertEqual(live.status_code, 200)
        live_json = live.json()
        self.assertEqual(live_json["status"], "alive")
        self.assertIn("service", live_json)
        self.assertIn("version", live_json)

        ready = self.client.get("/health/ready")
        self.assertEqual(ready.status_code, 200)
        ready_json = ready.json()
        self.assertEqual(ready_json["status"], "ready")
        self.assertEqual(ready_json["mappings_loaded"], 10)

    def test_readiness_returns_503_when_dataset_missing_or_malformed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            missing_app = create_app(
                config=AppConfig(mappings_path=Path(tmp_dir) / "secret_folder" / "missing.json")
            )
            missing_client = TestClient(missing_app)

            self.assertEqual(missing_client.get("/health").status_code, 200)
            ready = missing_client.get("/health/ready")
            self.assertEqual(ready.status_code, 503)
            body = ready.json()
            self.assertEqual(body["error_code"], ErrorCode.MISSING_MAPPING.value)
            self.assertNotIn("secret_folder", json.dumps(body))

            bad_file = Path(tmp_dir) / "bad.json"
            bad_file.write_text("{malformed", encoding="utf-8")
            bad_app = create_app(config=AppConfig(mappings_path=bad_file))
            bad_client = TestClient(bad_app)
            self.assertEqual(bad_client.get("/health").status_code, 200)
            self.assertEqual(bad_client.get("/health/ready").status_code, 503)

    def test_openapi_and_swagger_ui_available(self) -> None:
        openapi_res = self.client.get("/openapi.json")
        self.assertEqual(openapi_res.status_code, 200)
        spec = openapi_res.json()
        for path in (
            "/health",
            "/health/ready",
            "/mappings",
            "/mappings/{mapping_id}",
            "/identifiers/validate",
            "/verify",
        ):
            self.assertIn(path, spec["paths"])
        self.assertIn("VerificationRequest", spec["components"]["schemas"])
        self.assertIn("VerificationResponse", spec["components"]["schemas"])
        verify_post = spec["paths"]["/verify"]["post"]
        self.assertIn("examples", verify_post["requestBody"]["content"]["application/json"])
        self.assertIn(
            "examples",
            verify_post["responses"]["200"]["content"]["application/json"],
        )

        docs_res = self.client.get("/docs")
        self.assertEqual(docs_res.status_code, 200)
        self.assertIn("SwaggerUIBundle", docs_res.text)


class MappingEndpointTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = create_app(config=AppConfig(mappings_path=default_mappings_path()))
        self.client = TestClient(self.app)

    def test_list_mappings_and_filters(self) -> None:
        all_res = self.client.get("/mappings")
        self.assertEqual(all_res.status_code, 200)
        self.assertEqual(all_res.json()["total"], 10)

        by_project = self.client.get("/mappings", params={"project_id": "PRJ-002"})
        self.assertEqual(by_project.status_code, 200)
        self.assertEqual(by_project.json()["total"], 1)

        by_drawing = self.client.get("/mappings", params={"drawing_id": "DWG-001"})
        self.assertEqual(by_drawing.status_code, 200)
        self.assertEqual(by_drawing.json()["total"], 3)

        by_revision = self.client.get("/mappings", params={"drawing_revision": "REV-B"})
        self.assertEqual(by_revision.status_code, 200)
        self.assertEqual(by_revision.json()["total"], 2)

        by_cable = self.client.get("/mappings", params={"cable_id": "CBL-004"})
        self.assertEqual(by_cable.status_code, 200)
        self.assertEqual(by_cable.json()["total"], 2)

        by_status = self.client.get("/mappings", params={"approval_status": "PENDING"})
        self.assertEqual(by_status.status_code, 200)
        self.assertEqual(by_status.json()["total"], 1)
        self.assertEqual(by_status.json()["mappings"][0]["mapping_id"], "MAP-007")

    def test_get_mapping_by_id_and_404_and_invalid_filters(self) -> None:
        found = self.client.get("/mappings/MAP-001")
        self.assertEqual(found.status_code, 200)
        self.assertEqual(found.json()["cable_id"], "CBL-001")

        not_found = self.client.get("/mappings/MAP-999")
        self.assertEqual(not_found.status_code, 404)
        self.assertEqual(not_found.json()["error_code"], ErrorCode.MISSING_MAPPING.value)

        invalid_filter = self.client.get("/mappings", params={"cable_id": "cbl-001"})
        self.assertEqual(invalid_filter.status_code, 422)
        self.assertEqual(
            invalid_filter.json()["error_code"],
            ErrorCode.INVALID_IDENTIFIER_CASE.value,
        )

        invalid_status = self.client.get("/mappings", params={"approval_status": "BAD"})
        self.assertEqual(invalid_status.status_code, 422)
        self.assertEqual(invalid_status.json()["error_code"], ErrorCode.MALFORMED_REQUEST.value)


class IdentifierValidationEndpointTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = create_app(config=AppConfig(mappings_path=default_mappings_path()))
        self.client = TestClient(self.app)

    def test_valid_identifiers(self) -> None:
        for id_type, value in (
            ("CABLE", "CBL-001"),
            ("RECEPTACLE", "RCP-001"),
            ("CONNECTOR", "CON-001"),
        ):
            with self.subTest(id_type=id_type):
                res = self.client.post(
                    "/identifiers/validate",
                    json={"value": value, "identifier_type": id_type},
                )
                self.assertEqual(res.status_code, 200)
                body = res.json()
                self.assertTrue(body["valid"])
                self.assertEqual(body["value"], value)
                self.assertEqual(body["comparison_key"], value)
                self.assertIsNone(body["error_code"])

    def test_invalid_identifiers_and_malformed_requests(self) -> None:
        bad_cases = [
            ("cbl-001", "CABLE", ErrorCode.INVALID_IDENTIFIER_CASE.value),
            (" CBL-001", "CABLE", ErrorCode.WHITESPACE_IN_IDENTIFIER.value),
            ("CBL/001", "CABLE", ErrorCode.UNSUPPORTED_SEPARATOR.value),
        ]
        for value, id_type, expected_code in bad_cases:
            res = self.client.post(
                "/identifiers/validate",
                json={"value": value, "identifier_type": id_type},
            )
            self.assertEqual(res.status_code, 200)
            body = res.json()
            self.assertFalse(body["valid"])
            self.assertEqual(body["value"], value)
            self.assertIsNone(body["comparison_key"])
            self.assertEqual(body["error_code"], expected_code)

        unsupported_type = self.client.post(
            "/identifiers/validate",
            json={"value": "CBL-001", "identifier_type": "UNSUPPORTED_TYPE"},
        )
        self.assertEqual(unsupported_type.status_code, 422)
        self.assertEqual(
            unsupported_type.json()["error_code"],
            ErrorCode.MALFORMED_REQUEST.value,
        )

        missing_field = self.client.post(
            "/identifiers/validate",
            json={"value": "CBL-001"},
        )
        self.assertEqual(missing_field.status_code, 422)
        self.assertEqual(missing_field.json()["error_code"], ErrorCode.MALFORMED_REQUEST.value)


class VerificationEndpointTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = create_app(config=AppConfig(mappings_path=default_mappings_path()))
        self.client = TestClient(self.app)

    def test_cable_receptacle_match_and_mismatch(self) -> None:
        match_res = self.client.post(
            "/verify",
            json={
                "project_id": "PRJ-001",
                "drawing_id": "DWG-001",
                "drawing_revision": "REV-A",
                "cable_id": "CBL-001",
                "receptacle_id": "RCP-001",
            },
        )
        self.assertEqual(match_res.status_code, 200)
        self.assertEqual(match_res.json()["status"], VerificationStatus.MATCH.value)
        self.assertEqual(
            match_res.json()["verification_scope"],
            VerificationScope.CABLE_TO_RECEPTACLE.value,
        )

        mismatch_res = self.client.post(
            "/verify",
            json={
                "project_id": "PRJ-001",
                "drawing_id": "DWG-001",
                "drawing_revision": "REV-A",
                "cable_id": "CBL-001",
                "receptacle_id": "RCP-002",
            },
        )
        self.assertEqual(mismatch_res.status_code, 200)
        self.assertEqual(mismatch_res.json()["status"], VerificationStatus.MISMATCH.value)
        self.assertEqual(
            mismatch_res.json()["error_code"],
            ErrorCode.CABLE_RECEPTACLE_MISMATCH.value,
        )

    def test_single_pin_and_complete_multi_pin_verification(self) -> None:
        single_ok = self.client.post(
            "/verify",
            json={
                "project_id": "PRJ-001",
                "drawing_id": "DWG-001",
                "drawing_revision": "REV-A",
                "cable_id": "CBL-001",
                "receptacle_id": "RCP-001",
                "cable_pin": "A1",
                "receptacle_pin": "B1",
            },
        )
        self.assertEqual(single_ok.status_code, 200)
        self.assertEqual(single_ok.json()["status"], VerificationStatus.MATCH.value)
        self.assertEqual(
            single_ok.json()["verification_scope"],
            VerificationScope.SINGLE_PIN.value,
        )

        single_bad = self.client.post(
            "/verify",
            json={
                "project_id": "PRJ-001",
                "drawing_id": "DWG-001",
                "drawing_revision": "REV-A",
                "cable_id": "CBL-001",
                "receptacle_id": "RCP-001",
                "cable_pin": "A1",
                "receptacle_pin": "B2",
            },
        )
        self.assertEqual(single_bad.status_code, 200)
        self.assertEqual(single_bad.json()["status"], VerificationStatus.MISMATCH.value)
        self.assertEqual(single_bad.json()["error_code"], ErrorCode.PIN_MISMATCH.value)

        complete_ok = self.client.post(
            "/verify",
            json={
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
        )
        self.assertEqual(complete_ok.status_code, 200)
        self.assertEqual(complete_ok.json()["status"], VerificationStatus.MATCH.value)
        self.assertEqual(
            complete_ok.json()["verification_scope"],
            VerificationScope.COMPLETE_MAPPING.value,
        )

        incomplete = self.client.post(
            "/verify",
            json={
                "project_id": "PRJ-001",
                "drawing_id": "DWG-001",
                "drawing_revision": "REV-A",
                "cable_id": "CBL-001",
                "receptacle_id": "RCP-001",
                "pin_assignments": [{"cable_pin": "A1", "receptacle_pin": "B1"}],
            },
        )
        self.assertEqual(incomplete.status_code, 200)
        self.assertEqual(incomplete.json()["status"], VerificationStatus.BLOCKED.value)
        self.assertEqual(
            incomplete.json()["error_code"],
            ErrorCode.MISSING_PIN_REFERENCE.value,
        )
        self.assertEqual(
            incomplete.json()["pin_comparison_results"][1]["status"],
            PinComparisonStatus.MISSING.value,
        )

    def test_blocked_scenarios_and_malformed_requests(self) -> None:
        unapproved = self.client.post(
            "/verify",
            json={
                "project_id": "PRJ-001",
                "drawing_id": "DWG-003",
                "drawing_revision": "REV-A",
                "cable_id": "CBL-006",
                "receptacle_id": "RCP-007",
            },
        )
        self.assertEqual(unapproved.status_code, 200)
        self.assertEqual(unapproved.json()["status"], VerificationStatus.BLOCKED.value)
        self.assertEqual(unapproved.json()["error_code"], ErrorCode.UNAPPROVED_MAPPING.value)

        unknown_cable = self.client.post(
            "/verify",
            json={
                "project_id": "PRJ-001",
                "drawing_id": "DWG-001",
                "drawing_revision": "REV-A",
                "cable_id": "CBL-999",
                "receptacle_id": "RCP-001",
            },
        )
        self.assertEqual(unknown_cable.status_code, 200)
        self.assertEqual(unknown_cable.json()["status"], VerificationStatus.BLOCKED.value)
        self.assertEqual(unknown_cable.json()["error_code"], ErrorCode.UNKNOWN_CABLE_ID.value)

        rev_mismatch = self.client.post(
            "/verify",
            json={
                "project_id": "PRJ-001",
                "drawing_id": "DWG-002",
                "drawing_revision": "REV-A",
                "cable_id": "CBL-005",
                "receptacle_id": "RCP-006",
            },
        )
        self.assertEqual(rev_mismatch.status_code, 200)
        self.assertEqual(rev_mismatch.json()["status"], VerificationStatus.BLOCKED.value)
        self.assertEqual(rev_mismatch.json()["error_code"], ErrorCode.REVISION_MISMATCH.value)

        missing_context = self.client.post(
            "/verify",
            json={
                "project_id": "PRJ-001",
                "drawing_id": "DWG-001",
                "cable_id": "CBL-001",
                "receptacle_id": "RCP-001",
            },
        )
        self.assertEqual(missing_context.status_code, 200)
        self.assertEqual(missing_context.json()["status"], VerificationStatus.BLOCKED.value)
        self.assertEqual(missing_context.json()["error_code"], ErrorCode.MALFORMED_REQUEST.value)

        malformed_json = self.client.post(
            "/verify",
            content="{not-valid-json",
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(malformed_json.status_code, 422)
        self.assertEqual(malformed_json.json()["error_code"], ErrorCode.MALFORMED_REQUEST.value)

        list_body = self.client.post("/verify", json=["bad"])
        self.assertEqual(list_body.status_code, 422)

    def test_ambiguous_dataset_via_temp_file_returns_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            ambiguous_app = create_app(
                config=AppConfig(mappings_path=_sample_conflict_dataset(tmp_dir))
            )
            client = TestClient(ambiguous_app)
            res = client.post(
                "/verify",
                json={
                    "project_id": "PRJ-001",
                    "drawing_id": "DWG-001",
                    "drawing_revision": "REV-A",
                    "cable_id": "CBL-001",
                    "receptacle_id": "RCP-001",
                },
            )
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["status"], VerificationStatus.BLOCKED.value)
            self.assertEqual(res.json()["error_code"], ErrorCode.AMBIGUOUS_MAPPING.value)


class ErrorHandlingAndCorrelationTests(unittest.TestCase):
    def test_unexpected_repository_and_verifier_errors_hide_stack_traces(self) -> None:
        app = create_app(config=AppConfig(mappings_path=default_mappings_path()))

        def broken_repo() -> object:
            raise MappingIntegrityError("Simulated internal repository failure at F:\\secret")

        app.dependency_overrides[get_repository] = broken_repo
        client = TestClient(app, raise_server_exceptions=False)
        repo_err = client.get("/mappings")
        self.assertEqual(repo_err.status_code, 503)
        self.assertEqual(repo_err.json()["error_code"], ErrorCode.MISSING_MAPPING.value)
        self.assertNotIn("Traceback", repo_err.text)
        self.assertNotIn("secret", repo_err.text)

        app.dependency_overrides.clear()

        def exploding_verifier(_repo: object, _payload: object) -> object:
            raise RuntimeError("Simulated sensitive internal crash")

        app.dependency_overrides[get_verifier] = lambda: exploding_verifier
        verify_err = client.post(
            "/verify",
            headers={"X-Request-ID": "REQ-ERR-500"},
            json={
                "project_id": "PRJ-001",
                "drawing_id": "DWG-001",
                "drawing_revision": "REV-A",
                "cable_id": "CBL-001",
                "receptacle_id": "RCP-001",
            },
        )
        self.assertEqual(verify_err.status_code, 500)
        self.assertEqual(verify_err.headers.get("X-Request-ID"), "REQ-ERR-500")
        body = verify_err.json()
        self.assertEqual(body["error_code"], "INTERNAL_SERVER_ERROR")
        self.assertNotIn("Simulated sensitive", verify_err.text)
        self.assertNotIn("Traceback", verify_err.text)

    def test_request_correlation_id_in_headers_and_logs(self) -> None:
        import io
        import logging

        app = create_app(config=AppConfig(mappings_path=default_mappings_path()))
        client = TestClient(app)

        app_logger = logging.getLogger("app")
        stream = io.StringIO()
        handler = app_logger.handlers[0]
        original_stream = handler.stream  # type: ignore[attr-defined]
        handler.stream = stream  # type: ignore[attr-defined]
        try:
            res = client.post(
                "/verify",
                headers={"X-Request-ID": "REQ-DEMO-123"},
                json={
                    "project_id": "PRJ-001",
                    "drawing_id": "DWG-001",
                    "drawing_revision": "REV-A",
                    "cable_id": "CBL-001",
                    "receptacle_id": "RCP-001",
                },
            )
        finally:
            handler.stream = original_stream  # type: ignore[attr-defined]

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers.get("X-Request-ID"), "REQ-DEMO-123")
        log_output = stream.getvalue()
        self.assertIn("request_id=REQ-DEMO-123", log_output)
        self.assertIn("app.main", log_output)
        self.assertIn("app.verifier", log_output)

        auto_res = client.get("/health")
        self.assertEqual(auto_res.status_code, 200)
        self.assertTrue(auto_res.headers.get("X-Request-ID"))

    def test_cors_headers_allow_vite_dev_origin_and_expose_request_id(self) -> None:
        app = create_app(config=AppConfig(mappings_path=default_mappings_path()))
        client = TestClient(app)

        preflight = client.options(
            "/verify",
            headers={
                "Origin": "http://127.0.0.1:5173",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type, X-Request-ID",
            },
        )
        self.assertEqual(preflight.status_code, 200)
        self.assertEqual(
            preflight.headers.get("access-control-allow-origin"),
            "http://127.0.0.1:5173",
        )

        get_res = client.get("/health", headers={"Origin": "http://localhost:5173"})
        self.assertEqual(get_res.status_code, 200)
        self.assertEqual(
            get_res.headers.get("access-control-allow-origin"),
            "http://localhost:5173",
        )
        self.assertIn(
            "X-Request-ID",
            get_res.headers.get("access-control-expose-headers", ""),
        )


if __name__ == "__main__":
    unittest.main()
