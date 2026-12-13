"""JSON mapping repository and storage-boundary integrity checks.

This module is responsible exclusively for loading, validating, indexing, and
retrieving wiring mapping records. Verification business logic (match, mismatch,
and ambiguity blocking decisions) belongs in a separate verification module.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Protocol, runtime_checkable

from pydantic import ValidationError

from app.labels import (
    IdentifierType,
    identifier_comparison_key,
    validate_cable_id,
    validate_drawing_id,
    validate_drawing_revision,
    validate_mapping_id,
    validate_project_id,
)
from app.models import WiringMapping, WiringMappingDataset


class StorageError(Exception):
    """Base exception for wiring mapping storage failures."""


class MappingFileNotFoundError(StorageError):
    """Raised when the configured wiring mapping dataset file does not exist."""


class InvalidMappingFileError(StorageError):
    """Raised when a mapping file is empty, malformed JSON, or fails schema validation."""


class MappingIntegrityError(StorageError):
    """Raised when structurally valid records violate storage integrity invariants."""


@dataclass(frozen=True)
class DatasetMetadata:
    """Read-only metadata describing the loaded wiring mapping dataset."""

    dataset_name: str
    schema_version: str
    is_demonstration_data: bool
    disclaimer: str
    total_mappings: int


@runtime_checkable
class MappingRepository(Protocol):
    """Storage abstraction separating verification logic from persistence details."""

    def get_dataset_metadata(self) -> DatasetMetadata:
        """Return descriptive metadata for the loaded dataset."""
        ...

    def get_all(self) -> list[WiringMapping]:
        """Return all stored wiring mappings in deterministic order."""
        ...

    def get_by_mapping_id(self, mapping_id: str) -> WiringMapping | None:
        """Return a single mapping by its unique mapping ID, or None if absent."""
        ...

    def get_by_project(self, project_id: str) -> list[WiringMapping]:
        """Return all mappings belonging to the given project ID."""
        ...

    def get_by_drawing(
        self,
        drawing_id: str,
        *,
        project_id: str | None = None,
    ) -> list[WiringMapping]:
        """Return all mappings for a drawing ID, optionally filtered by project."""
        ...

    def get_by_drawing_revision(
        self,
        drawing_id: str,
        drawing_revision: str,
        *,
        project_id: str | None = None,
    ) -> list[WiringMapping]:
        """Return all mappings matching drawing ID and revision."""
        ...

    def get_by_revision(self, drawing_revision: str) -> list[WiringMapping]:
        """Return all mappings matching a given drawing revision."""
        ...

    def get_by_cable(
        self,
        cable_id: str,
        *,
        project_id: str | None = None,
        drawing_id: str | None = None,
        drawing_revision: str | None = None,
    ) -> list[WiringMapping]:
        """Return all mappings for a cable ID, optionally scoped by project/drawing/revision."""
        ...


def default_mappings_path() -> Path:
    """Return the cross-platform path to the demonstration JSON dataset."""
    repo_root = Path(__file__).resolve().parents[2]
    return repo_root / "samples" / "wiring_mappings.json"


def _format_validation_error(exc: ValidationError) -> str:
    """Summarize Pydantic validation errors concisely without stack traces."""
    parts: list[str] = []
    for err in exc.errors()[:5]:
        loc = ".".join(str(segment) for segment in err.get("loc", ())) or "root"
        msg = err.get("msg", "validation error")
        parts.append(f"{loc}: {msg}")
    remaining = len(exc.errors()) - len(parts)
    suffix = f" (+{remaining} more)" if remaining > 0 else ""
    return "; ".join(parts) + suffix


class JsonMappingRepository:
    """JSON-backed implementation of MappingRepository with strict load-time checks."""

    def __init__(self, file_path: str | Path) -> None:
        path = Path(file_path)
        self._source_name = path.name or "wiring_mappings.json"
        dataset = self._load_and_validate_dataset(path)
        self._validate_storage_integrity(dataset.mappings)

        ordered = sorted(
            dataset.mappings,
            key=lambda item: (
                identifier_comparison_key(item.project_id, IdentifierType.PROJECT),
                identifier_comparison_key(item.drawing_id, IdentifierType.DRAWING),
                identifier_comparison_key(
                    item.drawing_revision, IdentifierType.DRAWING_REVISION
                ),
                identifier_comparison_key(item.mapping_id, IdentifierType.MAPPING),
            ),
        )
        self._mappings: tuple[WiringMapping, ...] = tuple(
            mapping.model_copy(deep=True) for mapping in ordered
        )
        self._by_mapping_id: dict[str, WiringMapping] = {
            identifier_comparison_key(m.mapping_id, IdentifierType.MAPPING): m
            for m in self._mappings
        }
        self._metadata = DatasetMetadata(
            dataset_name=dataset.dataset_name,
            schema_version=dataset.schema_version,
            is_demonstration_data=dataset.is_demonstration_data,
            disclaimer=dataset.disclaimer,
            total_mappings=len(self._mappings),
        )

    def _load_and_validate_dataset(self, path: Path) -> WiringMappingDataset:
        if not path.exists() or not path.is_file():
            raise MappingFileNotFoundError(
                f"Wiring mapping dataset file '{self._source_name}' was not found."
            )

        try:
            raw_text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise InvalidMappingFileError(
                f"Unable to read wiring mapping dataset file '{self._source_name}'."
            ) from exc

        if raw_text.strip() == "":
            raise InvalidMappingFileError(
                f"Wiring mapping dataset file '{self._source_name}' is empty."
            )

        try:
            raw_data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise InvalidMappingFileError(
                f"Wiring mapping dataset '{self._source_name}' contains malformed JSON "
                f"(line {exc.lineno}, column {exc.colno})."
            ) from exc

        if not isinstance(raw_data, dict):
            raise InvalidMappingFileError(
                f"Wiring mapping dataset '{self._source_name}' root must be a JSON object."
            )

        try:
            return WiringMappingDataset.model_validate(raw_data)
        except ValidationError as exc:
            raise InvalidMappingFileError(
                f"Wiring mapping dataset '{self._source_name}' failed schema validation: "
                f"{_format_validation_error(exc)}"
            ) from exc

    @staticmethod
    def _validate_storage_integrity(mappings: list[WiringMapping]) -> None:
        """Enforce structural uniqueness while preserving semantic conflicts for verifier.py."""
        seen_mapping_ids: set[str] = set()
        for mapping in mappings:
            mapping_key = identifier_comparison_key(
                mapping.mapping_id, IdentifierType.MAPPING
            )
            if mapping_key in seen_mapping_ids:
                raise MappingIntegrityError(
                    f"Duplicate mapping_id '{mapping.mapping_id}' detected in dataset."
                )
            seen_mapping_ids.add(mapping_key)

    def get_dataset_metadata(self) -> DatasetMetadata:
        """Return immutable metadata describing the loaded dataset."""
        return self._metadata

    def get_all(self) -> list[WiringMapping]:
        """Return deep copies of all stored mappings in deterministic order."""
        return [mapping.model_copy(deep=True) for mapping in self._mappings]

    def get_by_mapping_id(self, mapping_id: str) -> WiringMapping | None:
        """Return a deep copy of the mapping matching mapping_id, or None if not found."""
        validated = validate_mapping_id(mapping_id)
        key = identifier_comparison_key(validated, IdentifierType.MAPPING)
        found = self._by_mapping_id.get(key)
        return found.model_copy(deep=True) if found is not None else None

    def get_by_project(self, project_id: str) -> list[WiringMapping]:
        """Return deep copies of all mappings for the given project ID."""
        project_key = identifier_comparison_key(
            validate_project_id(project_id), IdentifierType.PROJECT
        )
        return [
            mapping.model_copy(deep=True)
            for mapping in self._mappings
            if identifier_comparison_key(mapping.project_id, IdentifierType.PROJECT)
            == project_key
        ]

    def get_by_drawing(
        self,
        drawing_id: str,
        *,
        project_id: str | None = None,
    ) -> list[WiringMapping]:
        """Return deep copies of mappings matching drawing_id and optional project_id."""
        drawing_key = identifier_comparison_key(
            validate_drawing_id(drawing_id), IdentifierType.DRAWING
        )
        project_key = (
            identifier_comparison_key(
                validate_project_id(project_id), IdentifierType.PROJECT
            )
            if project_id is not None
            else None
        )
        results: list[WiringMapping] = []
        for mapping in self._mappings:
            if (
                identifier_comparison_key(mapping.drawing_id, IdentifierType.DRAWING)
                != drawing_key
            ):
                continue
            if (
                project_key is not None
                and identifier_comparison_key(mapping.project_id, IdentifierType.PROJECT)
                != project_key
            ):
                continue
            results.append(mapping.model_copy(deep=True))
        return results

    def get_by_drawing_revision(
        self,
        drawing_id: str,
        drawing_revision: str,
        *,
        project_id: str | None = None,
    ) -> list[WiringMapping]:
        """Return deep copies of mappings matching drawing_id, revision, and optional project."""
        revision_key = identifier_comparison_key(
            validate_drawing_revision(drawing_revision),
            IdentifierType.DRAWING_REVISION,
        )
        return [
            mapping
            for mapping in self.get_by_drawing(drawing_id, project_id=project_id)
            if identifier_comparison_key(
                mapping.drawing_revision, IdentifierType.DRAWING_REVISION
            )
            == revision_key
        ]

    def get_by_revision(self, drawing_revision: str) -> list[WiringMapping]:
        """Return deep copies of all mappings matching the given drawing revision."""
        revision_key = identifier_comparison_key(
            validate_drawing_revision(drawing_revision),
            IdentifierType.DRAWING_REVISION,
        )
        return [
            mapping.model_copy(deep=True)
            for mapping in self._mappings
            if identifier_comparison_key(
                mapping.drawing_revision, IdentifierType.DRAWING_REVISION
            )
            == revision_key
        ]

    def get_by_cable(
        self,
        cable_id: str,
        *,
        project_id: str | None = None,
        drawing_id: str | None = None,
        drawing_revision: str | None = None,
    ) -> list[WiringMapping]:
        """Return deep copies of mappings matching cable_id and any optional scope filters."""
        cable_key = identifier_comparison_key(
            validate_cable_id(cable_id), IdentifierType.CABLE
        )
        project_key = (
            identifier_comparison_key(
                validate_project_id(project_id), IdentifierType.PROJECT
            )
            if project_id is not None
            else None
        )
        drawing_key = (
            identifier_comparison_key(
                validate_drawing_id(drawing_id), IdentifierType.DRAWING
            )
            if drawing_id is not None
            else None
        )
        revision_key = (
            identifier_comparison_key(
                validate_drawing_revision(drawing_revision),
                IdentifierType.DRAWING_REVISION,
            )
            if drawing_revision is not None
            else None
        )

        results: list[WiringMapping] = []
        for mapping in self._mappings:
            if (
                identifier_comparison_key(mapping.cable_id, IdentifierType.CABLE)
                != cable_key
            ):
                continue
            if (
                project_key is not None
                and identifier_comparison_key(mapping.project_id, IdentifierType.PROJECT)
                != project_key
            ):
                continue
            if (
                drawing_key is not None
                and identifier_comparison_key(mapping.drawing_id, IdentifierType.DRAWING)
                != drawing_key
            ):
                continue
            if (
                revision_key is not None
                and identifier_comparison_key(
                    mapping.drawing_revision, IdentifierType.DRAWING_REVISION
                )
                != revision_key
            ):
                continue
            results.append(mapping.model_copy(deep=True))
        return results


__all__ = [
    "DatasetMetadata",
    "InvalidMappingFileError",
    "JsonMappingRepository",
    "MappingFileNotFoundError",
    "MappingIntegrityError",
    "MappingRepository",
    "StorageError",
    "default_mappings_path",
]
