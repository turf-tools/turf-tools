import os
import tempfile
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings


def _default_database_url() -> str:
    """Dev Postgres fallback — mirrors packages/db/src/index.ts."""
    if os.environ.get("NODE_ENV") == "production":
        raise ValueError("DATABASE_URL is required in production.")
    if url := os.environ.get("DATABASE_URL"):
        return url
    return "postgres://postgres:postgres@127.0.0.1:5432/postgres"


def _default_catalog_url(data: dict) -> str | None:
    """Dev puts both DuckLake catalogs in the operational Postgres
    (concurrency-safe, so import jobs don't fight the serving connection over a
    single-writer local file), wherever `database_url` came from: the
    environment or `.env`. Prod sets them explicitly; unset in prod is a local
    file. Only the default: a catalog URL given as None stays None, a local
    file in any environment."""
    return None if os.environ.get("NODE_ENV") == "production" else data["database_url"]


def _default_keep_import_intermediates() -> bool:
    """Dev keeps every pipeline table for debugging; deployments keep only what
    the app reads after import."""
    return os.environ.get("NODE_ENV") != "production"


def _default_import_uploads_dir() -> str:
    """Stage under the process temp dir so abandoned uploads can be reaped by
    the OS; the import job still deletes each tree once it finishes with it."""
    return str(Path(tempfile.gettempdir()) / "turf-tools-import-uploads")


class StorageConfig(BaseSettings):
    """S3-compatible object storage for the deployment.

    One bucket per deployment; the lakes and the search index are separated by
    prefix inside it, so a single credential covers everything.
    """

    model_config = {"env_prefix": "STORAGE_"}

    endpoint_url: str = ""
    access_key_id: str = ""
    secret_access_key: str = ""
    bucket: str = ""
    region: str = "auto"
    # DuckDB addressing style: `path`, or `vhost` for providers that require it.
    url_style: str = "path"


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = {"env_file": ".env"}

    database_url: str = Field(
        default_factory=_default_database_url,
        description="PostgreSQL connection URL for operational data shared with the web app.",
    )

    # Declared after `database_url`, which their dev default reads.
    ducklake_metadata_postgres_url: str | None = Field(
        default_factory=_default_catalog_url,
        description=(
            "PostgreSQL connection URL for the DuckLake metadata catalog. None uses a local DuckDB file; "
            "unset, it's the operational database in dev and None in production."
        ),
    )
    # Postgres schema holding this catalog's metadata tables. Same names in
    # every environment: dev shares one Postgres DB across catalogs via these
    # schemas; prod gives each catalog its own DB but keeps the schema name.
    ducklake_meta_schema: str = "catalog"

    ducklake_geo_metadata_postgres_url: str | None = Field(
        default_factory=_default_catalog_url,
        description=(
            "PostgreSQL connection URL for the geo DuckLake metadata catalog. None uses a local DuckDB file; "
            "unset, it's the operational database in dev and None in production."
        ),
    )
    ducklake_geo_meta_schema: str = "catalog_geo"

    storage: StorageConfig = Field(default_factory=StorageConfig)
    ducklake_prefix: str = Field(default="ducklake", description="Key prefix for the person lake.")
    ducklake_geo_prefix: str = Field(default="ducklake-geo", description="Key prefix for the geo lake.")
    keep_import_intermediates: bool = Field(
        default_factory=_default_keep_import_intermediates,
        description="Keep a version's pipeline tables after import instead of dropping them.",
    )

    # Reference-data vintages. Each import fetches the counties and states its
    # own addresses need (`tiger.geo_extent`).
    tiger_year: str = Field(
        default="2024",
        description="TIGER/Line vintage year to download.",
    )
    tiger_data_dir: str = Field(
        default="./tiger_cache",
        description="Local directory to cache downloaded TIGER shapefiles.",
    )

    # Pin a Geofabrik Jan-1 snapshot (YYMMDD): dailies and monthlies rotate
    # out within weeks to months, while Jan-1 files stay up for years. Only
    # read when a state's OSM tables are first built; bumping it doesn't
    # refresh states already built.
    osm_snapshot: str = Field(
        default="260101",
        description="Geofabrik snapshot date (YYMMDD) of the per-state OSM extracts to ingest.",
    )
    osm_data_dir: str = Field(
        default="./osm_cache",
        description="Local directory to cache downloaded OSM PBFs.",
    )
    osmium_binary: str = Field(
        default="osmium",
        description="Path to the osmium-tool CLI used for OSM building extraction.",
    )
    import_uploads_dir: str = Field(
        default_factory=_default_import_uploads_dir,
        description=(
            "Directory for voter-file uploads staged by POST /import-uploads. "
            "Defaults to a subdirectory of the process temp dir so abandoned "
            "uploads are eligible for OS cleanup."
        ),
    )

    quickwit_batch_size: int = Field(
        default=1_000_000,
        description=(
            "Number of voter records to stream per Quickwit local-ingest batch. "
            "1,000,000 is the conservative default; larger batch sizes may be faster "
            "if the builder machine has enough memory."
        ),
    )
    quickwit_url: str = Field(
        default="http://127.0.0.1:7280",
        description="Base URL of the Quickwit searcher's REST API (index create + search).",
    )
    quickwit_binary: str = Field(
        default="quickwit",
        description="Path to the Quickwit CLI binary used for `tool local-ingest`.",
    )
    quickwit_config_path: str = Field(
        default="quickwit/node.yaml",
        description="Quickwit node config passed to `local-ingest` (carries the metastore URI).",
    )


def get_settings() -> Settings:
    """Create and return application settings from environment variables."""
    return Settings()
