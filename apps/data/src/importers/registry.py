"""Importer registry — maps a dataset's `importer` name to its class.

Kept in its own module (not `importers/__init__`) so importing the base contract
doesn't pull in every concrete importer, which would cycle back through
`src.tables`. The import job resolves importers through here.
"""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import TYPE_CHECKING

from src.importers.base import ImporterSpec, importer_spec
from src.importers.fl_voter_file import FlVoterFileImporter
from src.importers.ga_voter_file import GaVoterFileImporter
from src.importers.generic_csv import GenericCsvImporter
from src.importers.il_voter_file import IlVoterFileImporter
from src.importers.mi_voter_file import MiVoterFileImporter
from src.importers.ny_voter_file import NyVoterFileImporter

if TYPE_CHECKING:
    from src.importers.base import Importer

IMPORTERS: dict[str, type[Importer]] = {
    NyVoterFileImporter.name: NyVoterFileImporter,
    FlVoterFileImporter.name: FlVoterFileImporter,
    GaVoterFileImporter.name: GaVoterFileImporter,
    MiVoterFileImporter.name: MiVoterFileImporter,
    IlVoterFileImporter.name: IlVoterFileImporter,
    GenericCsvImporter.name: GenericCsvImporter,
}


def get_importer(name: str) -> type[Importer]:
    """Resolve an importer name (as stored on `datasets.importer`) to its class."""
    importer = IMPORTERS.get(name)
    if importer is None:
        raise ValueError(f"Unknown importer: {name!r} (known: {sorted(IMPORTERS)})")
    return importer


def importer_specs() -> list[ImporterSpec]:
    """Every registered importer as the web offers it, in registry order."""
    return [importer_spec(importer) for importer in IMPORTERS.values()]


def source_example_path(importer_name: str, source_key: str) -> Path | None:
    """Filesystem path of a source's downloadable example, or None when the
    importer/source has none (or the file is missing)."""
    importer = IMPORTERS.get(importer_name)
    if importer is None:
        return None
    spec = next((s for s in importer.SOURCES if s.key == source_key), None)
    if spec is None or not spec.example:
        return None
    path = Path(inspect.getfile(importer)).parent / "sample_data" / spec.example
    return path if path.is_file() else None
