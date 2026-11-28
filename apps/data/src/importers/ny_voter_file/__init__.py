"""The New York voter-file importer package.

Convention: each importer package defines its `Importer` in `importer.py`;
supporting stages (`decode`, `transform`, `voting_history`, `manifest`) live in
sibling modules. This `__init__` just re-exports the importer class.
"""

from src.importers.ny_voter_file.importer import NyVoterFileImporter

__all__ = ["NyVoterFileImporter"]
