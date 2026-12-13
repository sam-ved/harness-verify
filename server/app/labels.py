"""Standardized labels, enumerations, and identifier validation rules.

This module is intentionally independent of FastAPI and Pydantic so that
identifier rules, verification statuses, and error codes can be shared across
backend services, data loaders, and tests without framework coupling.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum
import re
from typing import Final
import unicodedata

MAX_IDENTIFIER_LENGTH: Final[int] = 64
MAX_PIN_DESIGNATOR_LENGTH: Final[int] = 32

UNSUPPORTED_SEPARATORS: Final[frozenset[str]] = frozenset(
    {
        "/",
        "\\",
        ".",
        ":",
        ";",
        ",",
        "|",
        "+",
        "=",
        "@",
        "#",
        "$",
        "%",
        "&",
        "*",
        "!",
        "?",
        "(",
        ")",
        "[",
        "]",
        "{",
        "}",
        "<",
        ">",
        '"',
        "'",
        "`",
        "~",
    }
)

_ALLOWED_IDENTIFIER_CHAR_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[A-Z0-9_-]+$")
_CONSECUTIVE_SEPARATOR_PATTERN: Final[re.Pattern[str]] = re.compile(r"[-_]{2,}")


class VerificationStatus(str, Enum):
    """Logical outcomes for cable-to-receptacle verification."""

    MATCH = "MATCH"
    MISMATCH = "MISMATCH"
    BLOCKED = "BLOCKED"

    @property
    def is_verified_match(self) -> bool:
        """Return True only when verification succeeded unambiguously."""
        return self is VerificationStatus.MATCH


class MappingApprovalStatus(str, Enum):
    """Lifecycle approval states for wiring mapping records."""

    APPROVED = "APPROVED"
    PENDING = "PENDING"
    DRAFT = "DRAFT"
    DEPRECATED = "DEPRECATED"
    REVOKED = "REVOKED"

    @property
    def is_approved(self) -> bool:
        """Return True only when the mapping is approved for assembly verification."""
        return self is MappingApprovalStatus.APPROVED


class IdentifierType(str, Enum):
    """Namespaces for distinct physical and engineering document identifiers."""

    PROJECT = "PROJECT"
    MAPPING = "MAPPING"
    CABLE = "CABLE"
    RECEPTACLE = "RECEPTACLE"
    CONNECTOR = "CONNECTOR"
    DRAWING = "DRAWING"
    DRAWING_REVISION = "DRAWING_REVISION"


class ConnectorType(str, Enum):
    """Generic demonstration connector classifications."""

    CIRCULAR = "CIRCULAR"
    RECTANGULAR = "RECTANGULAR"
    COAXIAL = "COAXIAL"
    FIBER_OPTIC = "FIBER_OPTIC"
    TERMINAL_BLOCK = "TERMINAL_BLOCK"


class ErrorCode(str, Enum):
    """Machine-readable error codes for validation and verification failures."""

    INVALID_INPUT_TYPE = "INVALID_INPUT_TYPE"
    EMPTY_IDENTIFIER = "EMPTY_IDENTIFIER"
    CONTROL_CHARACTER_IN_IDENTIFIER = "CONTROL_CHARACTER_IN_IDENTIFIER"
    WHITESPACE_IN_IDENTIFIER = "WHITESPACE_IN_IDENTIFIER"
    IDENTIFIER_TOO_LONG = "IDENTIFIER_TOO_LONG"
    UNSUPPORTED_SEPARATOR = "UNSUPPORTED_SEPARATOR"
    INVALID_IDENTIFIER_CASE = "INVALID_IDENTIFIER_CASE"
    INVALID_IDENTIFIER_CHARACTERS = "INVALID_IDENTIFIER_CHARACTERS"
    MALFORMED_IDENTIFIER_STRUCTURE = "MALFORMED_IDENTIFIER_STRUCTURE"
    IDENTIFIER_NAMESPACE_MISMATCH = "IDENTIFIER_NAMESPACE_MISMATCH"
    DUPLICATE_IDENTIFIER = "DUPLICATE_IDENTIFIER"
    INVALID_PIN_DESIGNATOR = "INVALID_PIN_DESIGNATOR"

    MISSING_CABLE_ID = "MISSING_CABLE_ID"
    MISSING_RECEPTACLE_ID = "MISSING_RECEPTACLE_ID"
    MISSING_PIN_REFERENCE = "MISSING_PIN_REFERENCE"
    UNKNOWN_CABLE_ID = "UNKNOWN_CABLE_ID"
    UNKNOWN_RECEPTACLE_ID = "UNKNOWN_RECEPTACLE_ID"
    UNKNOWN_PIN_ASSIGNMENT = "UNKNOWN_PIN_ASSIGNMENT"
    MISSING_MAPPING = "MISSING_MAPPING"
    UNAPPROVED_MAPPING = "UNAPPROVED_MAPPING"
    REVISION_MISMATCH = "REVISION_MISMATCH"
    AMBIGUOUS_MAPPING = "AMBIGUOUS_MAPPING"
    CABLE_RECEPTACLE_MISMATCH = "CABLE_RECEPTACLE_MISMATCH"
    CONNECTOR_MISMATCH = "CONNECTOR_MISMATCH"
    PIN_MISMATCH = "PIN_MISMATCH"
    DUPLICATE_PIN_ASSIGNMENT = "DUPLICATE_PIN_ASSIGNMENT"
    CONFLICTING_PIN_ASSIGNMENT = "CONFLICTING_PIN_ASSIGNMENT"
    MALFORMED_REQUEST = "MALFORMED_REQUEST"


class IdentifierValidationError(ValueError):
    """Raised when an identifier violates syntax, length, pattern, or uniqueness rules."""

    def __init__(
        self,
        error_code: ErrorCode,
        message: str,
        *,
        identifier_type: IdentifierType | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.identifier_type = identifier_type


@dataclass(frozen=True)
class IdentifierRule:
    """Configurable pattern rule for a single identifier namespace."""

    identifier_type: IdentifierType
    prefix: str
    pattern: re.Pattern[str]
    example: str
    max_length: int | None = None

    @classmethod
    def from_prefix(
        cls,
        identifier_type: IdentifierType,
        prefix: str,
        example: str,
        *,
        suffix_pattern: str = r"[A-Z0-9]+(?:[-_][A-Z0-9]+)*",
        max_length: int | None = None,
    ) -> IdentifierRule:
        """Build a rule enforcing `<prefix><suffix_pattern>`."""
        compiled = re.compile(rf"^{re.escape(prefix)}{suffix_pattern}$")
        return cls(
            identifier_type=identifier_type,
            prefix=prefix,
            pattern=compiled,
            example=example,
            max_length=max_length,
        )


@dataclass(frozen=True)
class IdentifierConfig:
    """Configurable policy governing identifier validation and comparison."""

    rules: Mapping[IdentifierType, IdentifierRule]
    max_length: int = MAX_IDENTIFIER_LENGTH
    allow_lowercase: bool = False

    def __post_init__(self) -> None:
        if self.max_length < 1:
            raise ValueError("max_length must be at least 1")
        missing = [item for item in IdentifierType if item not in self.rules]
        if missing:
            missing_names = ", ".join(item.value for item in missing)
            raise ValueError(f"Missing identifier rules for: {missing_names}")

    @classmethod
    def default(cls) -> IdentifierConfig:
        """Return the default demonstration identifier conventions."""
        rules: dict[IdentifierType, IdentifierRule] = {
            IdentifierType.PROJECT: IdentifierRule.from_prefix(
                IdentifierType.PROJECT,
                prefix="PRJ-",
                example="PRJ-001",
            ),
            IdentifierType.MAPPING: IdentifierRule.from_prefix(
                IdentifierType.MAPPING,
                prefix="MAP-",
                example="MAP-001",
            ),
            IdentifierType.CABLE: IdentifierRule.from_prefix(
                IdentifierType.CABLE,
                prefix="CBL-",
                example="CBL-001",
            ),
            IdentifierType.RECEPTACLE: IdentifierRule.from_prefix(
                IdentifierType.RECEPTACLE,
                prefix="RCP-",
                example="RCP-001",
            ),
            IdentifierType.CONNECTOR: IdentifierRule.from_prefix(
                IdentifierType.CONNECTOR,
                prefix="CON-",
                example="CON-001",
            ),
            IdentifierType.DRAWING: IdentifierRule.from_prefix(
                IdentifierType.DRAWING,
                prefix="DWG-",
                example="DWG-001",
            ),
            IdentifierType.DRAWING_REVISION: IdentifierRule.from_prefix(
                IdentifierType.DRAWING_REVISION,
                prefix="REV-",
                example="REV-A",
            ),
        }
        return cls(rules=rules, max_length=MAX_IDENTIFIER_LENGTH, allow_lowercase=False)

    def with_rule(self, rule: IdentifierRule) -> IdentifierConfig:
        """Return a copy of this configuration with one rule replaced."""
        updated = dict(self.rules)
        updated[rule.identifier_type] = rule
        return IdentifierConfig(
            rules=updated,
            max_length=self.max_length,
            allow_lowercase=self.allow_lowercase,
        )


DEFAULT_IDENTIFIER_CONFIG: Final[IdentifierConfig] = IdentifierConfig.default()


@dataclass(frozen=True)
class PinDesignatorConfig:
    """Configurable validation policy for connector pin designators (e.g., A1, B2, 14)."""

    pattern: re.Pattern[str] = field(
        default_factory=lambda: re.compile(r"^[A-Z0-9]+(?:[-_][A-Z0-9]+)*$")
    )
    max_length: int = MAX_PIN_DESIGNATOR_LENGTH
    allow_lowercase: bool = False
    example: str = "A1"

    def __post_init__(self) -> None:
        if self.max_length < 1 or self.max_length > MAX_IDENTIFIER_LENGTH:
            raise ValueError(
                f"max_length must be between 1 and {MAX_IDENTIFIER_LENGTH}"
            )


DEFAULT_PIN_DESIGNATOR_CONFIG: Final[PinDesignatorConfig] = PinDesignatorConfig()


def _has_control_character(value: str) -> bool:
    for ch in value:
        if ord(ch) < 0x20 or ord(ch) == 0x7F:
            return True
        if unicodedata.category(ch) in {"Cc", "Cf"}:
            return True
    return False


def _validate_base_characters(
    value: object,
    *,
    identifier_type: IdentifierType | None,
    max_length: int,
    allow_lowercase: bool,
) -> str:
    if not isinstance(value, str):
        raise IdentifierValidationError(
            ErrorCode.INVALID_INPUT_TYPE,
            f"Identifier must be a string, got {type(value).__name__}.",
            identifier_type=identifier_type,
        )

    if value == "" or value.strip() == "":
        raise IdentifierValidationError(
            ErrorCode.EMPTY_IDENTIFIER,
            "Identifier must not be empty or whitespace-only.",
            identifier_type=identifier_type,
        )

    if _has_control_character(value):
        raise IdentifierValidationError(
            ErrorCode.CONTROL_CHARACTER_IN_IDENTIFIER,
            "Identifier contains control characters.",
            identifier_type=identifier_type,
        )

    if any(ch.isspace() for ch in value):
        raise IdentifierValidationError(
            ErrorCode.WHITESPACE_IN_IDENTIFIER,
            "Identifier must not contain leading, trailing, or internal whitespace.",
            identifier_type=identifier_type,
        )

    if len(value) > max_length:
        raise IdentifierValidationError(
            ErrorCode.IDENTIFIER_TOO_LONG,
            f"Identifier length {len(value)} exceeds maximum of {max_length} characters.",
            identifier_type=identifier_type,
        )

    if any(ch in UNSUPPORTED_SEPARATORS for ch in value):
        raise IdentifierValidationError(
            ErrorCode.UNSUPPORTED_SEPARATOR,
            (
                "Identifier contains an unsupported separator; "
                "only hyphens '-' and underscores '_' are allowed."
            ),
            identifier_type=identifier_type,
        )

    if not allow_lowercase and any("a" <= ch <= "z" for ch in value):
        raise IdentifierValidationError(
            ErrorCode.INVALID_IDENTIFIER_CASE,
            "Identifier must use uppercase letters only.",
            identifier_type=identifier_type,
        )

    allowed_pattern = (
        re.compile(r"^[A-Za-z0-9_-]+$")
        if allow_lowercase
        else _ALLOWED_IDENTIFIER_CHAR_PATTERN
    )
    if not allowed_pattern.fullmatch(value):
        raise IdentifierValidationError(
            ErrorCode.INVALID_IDENTIFIER_CHARACTERS,
            (
                "Identifier contains disallowed characters; "
                "only ASCII letters/digits, '-' and '_' are permitted."
            ),
            identifier_type=identifier_type,
        )

    if value.startswith(("-", "_")) or value.endswith(("-", "_")):
        raise IdentifierValidationError(
            ErrorCode.MALFORMED_IDENTIFIER_STRUCTURE,
            "Identifier must not start or end with '-' or '_'.",
            identifier_type=identifier_type,
        )

    if _CONSECUTIVE_SEPARATOR_PATTERN.search(value):
        raise IdentifierValidationError(
            ErrorCode.MALFORMED_IDENTIFIER_STRUCTURE,
            "Identifier must not contain consecutive separators.",
            identifier_type=identifier_type,
        )

    return value


def validate_identifier(
    value: object,
    identifier_type: IdentifierType,
    *,
    config: IdentifierConfig | None = None,
) -> str:
    """Validate an identifier for a namespace and preserve its original string.

    Invalid identifiers are always rejected rather than silently normalized.
    """
    active_config = config or DEFAULT_IDENTIFIER_CONFIG
    rule = active_config.rules[identifier_type]
    effective_max_length = (
        min(active_config.max_length, rule.max_length)
        if rule.max_length is not None
        else active_config.max_length
    )

    validated = _validate_base_characters(
        value,
        identifier_type=identifier_type,
        max_length=effective_max_length,
        allow_lowercase=active_config.allow_lowercase,
    )

    if rule.prefix and not validated.startswith(rule.prefix):
        other_prefixes = [
            other_rule.prefix
            for other_type, other_rule in active_config.rules.items()
            if other_type is not identifier_type and other_rule.prefix
        ]
        if any(validated.startswith(prefix) for prefix in other_prefixes):
            raise IdentifierValidationError(
                ErrorCode.IDENTIFIER_NAMESPACE_MISMATCH,
                (
                    f"Identifier '{validated}' belongs to another namespace; "
                    f"expected {identifier_type.value} format (e.g., '{rule.example}')."
                ),
                identifier_type=identifier_type,
            )
        raise IdentifierValidationError(
            ErrorCode.MALFORMED_IDENTIFIER_STRUCTURE,
            (
                f"Identifier '{validated}' does not match expected {identifier_type.value} "
                f"format (e.g., '{rule.example}')."
            ),
            identifier_type=identifier_type,
        )

    if not rule.pattern.fullmatch(validated):
        raise IdentifierValidationError(
            ErrorCode.MALFORMED_IDENTIFIER_STRUCTURE,
            (
                f"Identifier '{validated}' does not match expected {identifier_type.value} "
                f"pattern (e.g., '{rule.example}')."
            ),
            identifier_type=identifier_type,
        )

    return validated


def validate_project_id(
    value: object,
    *,
    config: IdentifierConfig | None = None,
) -> str:
    """Validate a project identifier (default convention: PRJ-001)."""
    return validate_identifier(value, IdentifierType.PROJECT, config=config)


def validate_mapping_id(
    value: object,
    *,
    config: IdentifierConfig | None = None,
) -> str:
    """Validate a wiring mapping identifier (default convention: MAP-001)."""
    return validate_identifier(value, IdentifierType.MAPPING, config=config)


def validate_cable_id(
    value: object,
    *,
    config: IdentifierConfig | None = None,
) -> str:
    """Validate a cable identifier (default convention: CBL-001)."""
    return validate_identifier(value, IdentifierType.CABLE, config=config)


def validate_receptacle_id(
    value: object,
    *,
    config: IdentifierConfig | None = None,
) -> str:
    """Validate a receptacle identifier (default convention: RCP-001)."""
    return validate_identifier(value, IdentifierType.RECEPTACLE, config=config)


def validate_connector_id(
    value: object,
    *,
    config: IdentifierConfig | None = None,
) -> str:
    """Validate a connector identifier (default convention: CON-001)."""
    return validate_identifier(value, IdentifierType.CONNECTOR, config=config)


def validate_drawing_id(
    value: object,
    *,
    config: IdentifierConfig | None = None,
) -> str:
    """Validate a drawing identifier (default convention: DWG-001)."""
    return validate_identifier(value, IdentifierType.DRAWING, config=config)


def validate_drawing_revision(
    value: object,
    *,
    config: IdentifierConfig | None = None,
) -> str:
    """Validate a drawing revision identifier (default convention: REV-A)."""
    return validate_identifier(value, IdentifierType.DRAWING_REVISION, config=config)


def validate_pin_designator(
    value: object,
    *,
    config: PinDesignatorConfig | None = None,
) -> str:
    """Validate a connector pin designator without enforcing a fixed prefix."""
    active_config = config or DEFAULT_PIN_DESIGNATOR_CONFIG
    validated = _validate_base_characters(
        value,
        identifier_type=None,
        max_length=active_config.max_length,
        allow_lowercase=active_config.allow_lowercase,
    )
    if not active_config.pattern.fullmatch(validated):
        raise IdentifierValidationError(
            ErrorCode.INVALID_PIN_DESIGNATOR,
            (
                f"Pin designator '{validated}' does not match expected format "
                f"(e.g., '{active_config.example}')."
            ),
        )
    return validated


def pin_designator_comparison_key(
    value: object,
    *,
    config: PinDesignatorConfig | None = None,
) -> str:
    """Return the canonical comparison key for a validated pin designator."""
    active_config = config or DEFAULT_PIN_DESIGNATOR_CONFIG
    validated = validate_pin_designator(value, config=active_config)
    return validated.upper() if active_config.allow_lowercase else validated


def pin_designators_equal(
    left: object,
    right: object,
    *,
    config: PinDesignatorConfig | None = None,
) -> bool:
    """Compare two pin designators consistently after validating both."""
    return pin_designator_comparison_key(
        left, config=config
    ) == pin_designator_comparison_key(right, config=config)


def validate_reference_label(
    value: object,
    *,
    max_length: int = MAX_IDENTIFIER_LENGTH,
    allow_lowercase: bool = False,
) -> str:
    """Validate a general assembly or work-order reference without a fixed prefix."""
    return _validate_base_characters(
        value,
        identifier_type=None,
        max_length=max_length,
        allow_lowercase=allow_lowercase,
    )


def identifier_comparison_key(
    value: object,
    identifier_type: IdentifierType,
    *,
    config: IdentifierConfig | None = None,
) -> str:
    """Return the canonical comparison key for a validated identifier.

    Validates first without silently correcting malformed inputs. When
    ``allow_lowercase`` is enabled in a custom config, comparison folds to
    uppercase while display formatting remains preserved elsewhere.
    """
    active_config = config or DEFAULT_IDENTIFIER_CONFIG
    validated = validate_identifier(value, identifier_type, config=active_config)
    return validated.upper() if active_config.allow_lowercase else validated


def identifiers_equal(
    left: object,
    right: object,
    identifier_type: IdentifierType,
    *,
    config: IdentifierConfig | None = None,
) -> bool:
    """Compare two identifiers consistently after validating both."""
    return identifier_comparison_key(
        left, identifier_type, config=config
    ) == identifier_comparison_key(right, identifier_type, config=config)


@dataclass
class NamespaceRegistry:
    """Tracks validated identifiers and enforces uniqueness per namespace."""

    config: IdentifierConfig = field(default_factory=lambda: DEFAULT_IDENTIFIER_CONFIG)
    _items: dict[IdentifierType, dict[str, str]] = field(
        default_factory=lambda: {ns: {} for ns in IdentifierType}
    )

    def register(self, identifier_type: IdentifierType, value: object) -> str:
        """Validate and register an identifier, rejecting duplicates in the same namespace."""
        validated = validate_identifier(value, identifier_type, config=self.config)
        key = identifier_comparison_key(validated, identifier_type, config=self.config)
        namespace_map = self._items[identifier_type]
        if key in namespace_map:
            raise IdentifierValidationError(
                ErrorCode.DUPLICATE_IDENTIFIER,
                f"Duplicate {identifier_type.value} identifier '{validated}'.",
                identifier_type=identifier_type,
            )
        namespace_map[key] = validated
        return validated

    def contains(self, identifier_type: IdentifierType, value: object) -> bool:
        """Return True if the validated identifier is registered in the namespace."""
        key = identifier_comparison_key(value, identifier_type, config=self.config)
        return key in self._items[identifier_type]

    def values(self, identifier_type: IdentifierType) -> tuple[str, ...]:
        """Return registered identifiers in insertion order preserving display formatting."""
        return tuple(self._items[identifier_type].values())


def ensure_unique_identifiers(
    values: Iterable[object],
    identifier_type: IdentifierType,
    *,
    config: IdentifierConfig | None = None,
) -> tuple[str, ...]:
    """Validate a collection of identifiers and enforce namespace uniqueness."""
    registry = NamespaceRegistry(config=config or DEFAULT_IDENTIFIER_CONFIG)
    return tuple(registry.register(identifier_type, item) for item in values)


__all__ = [
    "ConnectorType",
    "DEFAULT_IDENTIFIER_CONFIG",
    "DEFAULT_PIN_DESIGNATOR_CONFIG",
    "ErrorCode",
    "IdentifierConfig",
    "IdentifierRule",
    "IdentifierType",
    "IdentifierValidationError",
    "MAX_IDENTIFIER_LENGTH",
    "MAX_PIN_DESIGNATOR_LENGTH",
    "MappingApprovalStatus",
    "NamespaceRegistry",
    "PinDesignatorConfig",
    "UNSUPPORTED_SEPARATORS",
    "VerificationStatus",
    "ensure_unique_identifiers",
    "identifier_comparison_key",
    "identifiers_equal",
    "pin_designator_comparison_key",
    "pin_designators_equal",
    "validate_cable_id",
    "validate_connector_id",
    "validate_drawing_id",
    "validate_drawing_revision",
    "validate_identifier",
    "validate_mapping_id",
    "validate_pin_designator",
    "validate_project_id",
    "validate_receptacle_id",
    "validate_reference_label",
]
