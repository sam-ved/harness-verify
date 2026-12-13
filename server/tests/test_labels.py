"""Unit tests for server/app/labels.py."""

from __future__ import annotations

import subprocess
import sys
import unittest

from app.labels import (
    ConnectorType,
    DEFAULT_IDENTIFIER_CONFIG,
    DEFAULT_PIN_DESIGNATOR_CONFIG,
    ErrorCode,
    IdentifierConfig,
    IdentifierRule,
    IdentifierType,
    IdentifierValidationError,
    MAX_IDENTIFIER_LENGTH,
    MAX_PIN_DESIGNATOR_LENGTH,
    MappingApprovalStatus,
    NamespaceRegistry,
    PinDesignatorConfig,
    VerificationStatus,
    ensure_unique_identifiers,
    identifier_comparison_key,
    identifiers_equal,
    pin_designator_comparison_key,
    pin_designators_equal,
    validate_cable_id,
    validate_connector_id,
    validate_drawing_id,
    validate_drawing_revision,
    validate_identifier,
    validate_mapping_id,
    validate_pin_designator,
    validate_project_id,
    validate_receptacle_id,
    validate_reference_label,
)


class EnumBehaviorTests(unittest.TestCase):
    def test_verification_status_values_and_safety_helper(self) -> None:
        self.assertEqual(
            [status.value for status in VerificationStatus],
            ["MATCH", "MISMATCH", "BLOCKED"],
        )
        self.assertTrue(VerificationStatus.MATCH.is_verified_match)
        self.assertFalse(VerificationStatus.MISMATCH.is_verified_match)
        self.assertFalse(VerificationStatus.BLOCKED.is_verified_match)
        self.assertEqual(VerificationStatus.MATCH, "MATCH")

    def test_mapping_approval_status_only_approved_permits_verification(self) -> None:
        self.assertTrue(MappingApprovalStatus.APPROVED.is_approved)
        for status in MappingApprovalStatus:
            if status is not MappingApprovalStatus.APPROVED:
                self.assertFalse(status.is_approved)

    def test_identifier_type_connector_type_and_error_codes_have_unique_values(self) -> None:
        for enum_cls in (IdentifierType, ConnectorType, ErrorCode):
            values = [member.value for member in enum_cls]
            self.assertEqual(len(values), len(set(values)), f"Duplicate values in {enum_cls}")
            for member in enum_cls:
                self.assertIsInstance(member, str)
                self.assertEqual(member.value, member.name)

    def test_labels_module_is_independent_of_fastapi_and_pydantic(self) -> None:
        code = (
            "import sys; "
            "import app.labels; "
            "assert 'fastapi' not in sys.modules; "
            "assert 'pydantic' not in sys.modules"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)


class IdentifierValidationTests(unittest.TestCase):
    def test_valid_default_conventions_preserve_original_formatting(self) -> None:
        samples = [
            (validate_project_id, "PRJ-001"),
            (validate_mapping_id, "MAP-001"),
            (validate_cable_id, "CBL-001"),
            (validate_cable_id, "CBL-001_A"),
            (validate_receptacle_id, "RCP-001"),
            (validate_receptacle_id, "RCP-102_MAIN"),
            (validate_connector_id, "CON-001"),
            (validate_drawing_id, "DWG-001"),
            (validate_drawing_id, "DWG-2026_01"),
            (validate_drawing_revision, "REV-A"),
            (validate_drawing_revision, "REV-A1"),
        ]
        for validator, raw in samples:
            with self.subTest(raw=raw):
                validated = validator(raw)
                self.assertEqual(validated, raw)

    def test_max_length_boundary(self) -> None:
        self.assertEqual(MAX_IDENTIFIER_LENGTH, 64)
        valid_64 = "CBL-" + ("0" * 60)
        self.assertEqual(len(valid_64), 64)
        self.assertEqual(validate_cable_id(valid_64), valid_64)

        invalid_65 = "CBL-" + ("0" * 61)
        self.assertEqual(len(invalid_65), 65)
        with self.assertRaises(IdentifierValidationError) as ctx:
            validate_cable_id(invalid_65)
        self.assertEqual(ctx.exception.error_code, ErrorCode.IDENTIFIER_TOO_LONG)

    def test_rejects_non_string_empty_and_whitespace_without_trimming(self) -> None:
        for bad_type in (None, 123, ["CBL-001"]):
            with self.assertRaises(IdentifierValidationError) as ctx:
                validate_cable_id(bad_type)
            self.assertEqual(ctx.exception.error_code, ErrorCode.INVALID_INPUT_TYPE)

        for empty_val in ("", "   ", "\t\n"):
            with self.assertRaises(IdentifierValidationError) as ctx:
                validate_cable_id(empty_val)
            self.assertEqual(ctx.exception.error_code, ErrorCode.EMPTY_IDENTIFIER)

        for spaced_val in (" CBL-001", "CBL-001 ", "CBL 001"):
            with self.assertRaises(IdentifierValidationError) as ctx:
                validate_cable_id(spaced_val)
            self.assertEqual(ctx.exception.error_code, ErrorCode.WHITESPACE_IN_IDENTIFIER)

    def test_rejects_control_characters(self) -> None:
        for ctrl_val in ("CBL-001\n", "CBL-001\r", "CBL-\x00001", "CBL-001\x7f", "CBL-\u200b001"):
            with self.assertRaises(IdentifierValidationError) as ctx:
                validate_cable_id(ctrl_val)
            self.assertEqual(
                ctx.exception.error_code,
                ErrorCode.CONTROL_CHARACTER_IN_IDENTIFIER,
            )

    def test_rejects_lowercase_and_unsupported_separators_without_correction(self) -> None:
        for lowercase_val in ("cbl-001", "CBL-001a", "rev-a"):
            with self.assertRaises(IdentifierValidationError) as ctx:
                identifier_type = (
                    IdentifierType.DRAWING_REVISION
                    if lowercase_val.startswith("rev")
                    else IdentifierType.CABLE
                )
                validate_identifier(lowercase_val, identifier_type)
            self.assertEqual(ctx.exception.error_code, ErrorCode.INVALID_IDENTIFIER_CASE)

        for sep_val in ("CBL/001", "CBL.001", "CBL:001", "CBL\\001", "CBL,001", "CBL+001"):
            with self.assertRaises(IdentifierValidationError) as ctx:
                validate_cable_id(sep_val)
            self.assertEqual(ctx.exception.error_code, ErrorCode.UNSUPPORTED_SEPARATOR)

    def test_rejects_disallowed_unicode_or_homoglyph_characters(self) -> None:
        cyrillic_c = "\u0421BL-001"
        for bad_chars in (cyrillic_c, "CBL-001é"):
            with self.assertRaises(IdentifierValidationError) as ctx:
                validate_cable_id(bad_chars)
            self.assertEqual(
                ctx.exception.error_code,
                ErrorCode.INVALID_IDENTIFIER_CHARACTERS,
            )

    def test_rejects_malformed_structure_and_namespace_mismatch(self) -> None:
        for malformed in ("-CBL-001", "CBL-001-", "CBL--001", "CBL-_001", "CBL-", "XYZ-001"):
            with self.assertRaises(IdentifierValidationError) as ctx:
                validate_cable_id(malformed)
            self.assertEqual(
                ctx.exception.error_code,
                ErrorCode.MALFORMED_IDENTIFIER_STRUCTURE,
            )

        with self.assertRaises(IdentifierValidationError) as ctx:
            validate_cable_id("RCP-001")
        self.assertEqual(ctx.exception.error_code, ErrorCode.IDENTIFIER_NAMESPACE_MISMATCH)

        with self.assertRaises(IdentifierValidationError) as ctx:
            validate_receptacle_id("CBL-001")
        self.assertEqual(ctx.exception.error_code, ErrorCode.IDENTIFIER_NAMESPACE_MISMATCH)


class ComparisonAndNamespaceUniquenessTests(unittest.TestCase):
    def test_consistent_comparison_rules(self) -> None:
        self.assertTrue(identifiers_equal("CBL-001", "CBL-001", IdentifierType.CABLE))
        self.assertFalse(identifiers_equal("CBL-001", "CBL-002", IdentifierType.CABLE))
        self.assertEqual(
            identifier_comparison_key("CBL-001_A", IdentifierType.CABLE),
            "CBL-001_A",
        )
        with self.assertRaises(IdentifierValidationError) as ctx:
            identifiers_equal("cbl-001", "CBL-001", IdentifierType.CABLE)
        self.assertEqual(ctx.exception.error_code, ErrorCode.INVALID_IDENTIFIER_CASE)

    def test_namespace_registry_enforces_uniqueness_per_namespace(self) -> None:
        registry = NamespaceRegistry()
        self.assertEqual(registry.register(IdentifierType.CABLE, "CBL-001"), "CBL-001")
        self.assertEqual(registry.register(IdentifierType.RECEPTACLE, "RCP-001"), "RCP-001")
        self.assertTrue(registry.contains(IdentifierType.CABLE, "CBL-001"))
        self.assertFalse(registry.contains(IdentifierType.CABLE, "CBL-002"))

        with self.assertRaises(IdentifierValidationError) as ctx:
            registry.register(IdentifierType.CABLE, "CBL-001")
        self.assertEqual(ctx.exception.error_code, ErrorCode.DUPLICATE_IDENTIFIER)

        self.assertEqual(registry.values(IdentifierType.CABLE), ("CBL-001",))

    def test_namespaces_are_independent_under_custom_unprefixed_rules(self) -> None:
        custom_config = IdentifierConfig(
            rules={
                ns: IdentifierRule.from_prefix(ns, prefix="", example="UNIT-001")
                for ns in IdentifierType
            }
        )
        registry = NamespaceRegistry(config=custom_config)
        self.assertEqual(registry.register(IdentifierType.CABLE, "UNIT-001"), "UNIT-001")
        self.assertEqual(registry.register(IdentifierType.RECEPTACLE, "UNIT-001"), "UNIT-001")

        with self.assertRaises(IdentifierValidationError) as ctx:
            registry.register(IdentifierType.CABLE, "UNIT-001")
        self.assertEqual(ctx.exception.error_code, ErrorCode.DUPLICATE_IDENTIFIER)

    def test_ensure_unique_identifiers_batch_validation(self) -> None:
        result = ensure_unique_identifiers(
            ["CBL-001", "CBL-002", "CBL-003_A"],
            IdentifierType.CABLE,
        )
        self.assertEqual(result, ("CBL-001", "CBL-002", "CBL-003_A"))

        with self.assertRaises(IdentifierValidationError) as ctx:
            ensure_unique_identifiers(["CBL-001", "CBL-001"], IdentifierType.CABLE)
        self.assertEqual(ctx.exception.error_code, ErrorCode.DUPLICATE_IDENTIFIER)


class ConfigurablePatternTests(unittest.TestCase):
    def test_custom_identifier_rule_and_max_length(self) -> None:
        custom_rule = IdentifierRule.from_prefix(
            IdentifierType.CABLE,
            prefix="HARN-",
            example="HARN-100",
            max_length=16,
        )
        custom_config = DEFAULT_IDENTIFIER_CONFIG.with_rule(custom_rule)

        self.assertEqual(validate_cable_id("HARN-100", config=custom_config), "HARN-100")

        with self.assertRaises(IdentifierValidationError) as ctx:
            validate_cable_id("CBL-001", config=custom_config)
        self.assertEqual(
            ctx.exception.error_code,
            ErrorCode.MALFORMED_IDENTIFIER_STRUCTURE,
        )

        with self.assertRaises(IdentifierValidationError) as len_ctx:
            validate_cable_id("HARN-123456789012", config=custom_config)
        self.assertEqual(len_ctx.exception.error_code, ErrorCode.IDENTIFIER_TOO_LONG)

    def test_invalid_identifier_config_rejected(self) -> None:
        with self.assertRaises(ValueError):
            IdentifierConfig(rules=DEFAULT_IDENTIFIER_CONFIG.rules, max_length=0)

        incomplete_rules = {
            ns: rule
            for ns, rule in DEFAULT_IDENTIFIER_CONFIG.rules.items()
            if ns is not IdentifierType.CONNECTOR
        }
        with self.assertRaises(ValueError):
            IdentifierConfig(rules=incomplete_rules)

    def test_pin_designator_validation_and_custom_rules(self) -> None:
        for valid_pin in ("A1", "B2", "14", "1", "PIN-1", "GND_1"):
            with self.subTest(pin=valid_pin):
                self.assertEqual(validate_pin_designator(valid_pin), valid_pin)

        self.assertTrue(pin_designators_equal("A1", "A1"))
        self.assertFalse(pin_designators_equal("A1", "B2"))
        self.assertEqual(pin_designator_comparison_key("14"), "14")
        self.assertEqual(
            DEFAULT_PIN_DESIGNATOR_CONFIG.max_length,
            MAX_PIN_DESIGNATOR_LENGTH,
        )

        with self.assertRaises(IdentifierValidationError) as case_ctx:
            validate_pin_designator("a1")
        self.assertEqual(case_ctx.exception.error_code, ErrorCode.INVALID_IDENTIFIER_CASE)

        with self.assertRaises(IdentifierValidationError) as sep_ctx:
            validate_pin_designator("A/1")
        self.assertEqual(sep_ctx.exception.error_code, ErrorCode.UNSUPPORTED_SEPARATOR)

        with self.assertRaises(IdentifierValidationError) as len_ctx:
            validate_pin_designator("P" * (MAX_PIN_DESIGNATOR_LENGTH + 1))
        self.assertEqual(len_ctx.exception.error_code, ErrorCode.IDENTIFIER_TOO_LONG)

        import re

        numeric_only = PinDesignatorConfig(
            pattern=re.compile(r"^[0-9]{1,4}$"),
            max_length=4,
            example="14",
        )
        self.assertEqual(validate_pin_designator("14", config=numeric_only), "14")
        with self.assertRaises(IdentifierValidationError) as pin_ctx:
            validate_pin_designator("A1", config=numeric_only)
        self.assertEqual(pin_ctx.exception.error_code, ErrorCode.INVALID_PIN_DESIGNATOR)

    def test_reference_label_validation(self) -> None:
        self.assertEqual(validate_reference_label("WO-2026-001"), "WO-2026-001")
        with self.assertRaises(IdentifierValidationError) as ctx:
            validate_reference_label("wo 2026")
        self.assertEqual(ctx.exception.error_code, ErrorCode.WHITESPACE_IN_IDENTIFIER)


if __name__ == "__main__":
    unittest.main()
