# Turf Tools

> Open source canvassing platform and mobile app.

The software in this repository includes three key components: (1) performant voter file data processing (including a fully open source geocoding pipeline) (2) a canvassing application that runs natively on iOS and Android (3) a web platform for creating segments, scripts, and campaigns, and for cutting turf. Together, they make it easy to run a large-scale canvassing operation.

The project is in active development, but it's already being used in production in multiple states.

## Contributing

We're excited to build a community of folks that are deploying the platform, providing feedback, and contributing to the codebase. If you're using or deploying Turf Tools and run into trouble, please open an [issue](https://github.com/turf-tools/turf-tools/issues). If you're interested in contributing, it's still best to start with an issue rather than a pull request, so we can first discuss the design of any potential changes and how they might fit in with ongoing work. We might also reach out to learn more about what you're doing, and help bring you into the project. Anything that touches the core data model and/or UX will involve a lot more discussion, but it'll be fun!

Thanks to everyone who has contributed to the project thus far: [@freeman-lab](https://github.com/freeman-lab), [@ben-pr-p](https://github.com/@ben-pr-p), [@imle](https://github.com/imle), [@joolean](https://github.com/joolean), [@pjsier](https://github.com/pjsier), [@alexwade13](https://github.com/alexwade13).

## Deployment

Turf Tools is decentralized by design, built for multiple deployments each running multiple organizations. The same native application can load turf from any deployment. To host your own deployment, see the guide in [deploy/README.md](deploy/README.md). The rest of this README covers the development environment.

## Prerequisites

You'll need to have these installed to run the development environment.

- [Node.js](https://nodejs.org/) >= 22.12
- [pnpm](https://pnpm.io/) enabled via `corepack enable`
- [Docker](https://www.docker.com/) (for the development Postgres)
- [uv](https://docs.astral.sh/uv/) `curl -LsSf https://astral.sh/uv/install.sh | sh`
- [Quickwit](https://quickwit.io/) `curl -L https://install.quickwit.io | sh` (on PATH, or set `QUICKWIT_BINARY` in `apps/data/.env`)
- [osmium-tool](https://osmcode.org/osmium-tool/) (for OSM geocoding; on PATH, or set `OSMIUM_BINARY` in `apps/data/.env`)
- [Xcode](https://developer.apple.com/xcode/) (optional, for iOS simulator)

## Setup

Once the above are installed, run this to install both Node and Python dependencies.

```bash
pnpm bootstrap
```

Then create local env files from the committed examples:

```bash
for d in apps/web apps/data apps/native packages/db; do cp $d/.env.example $d/.env; done
```

Two things to fill in: a [MapTiler](https://www.maptiler.com/) API key (`VITE_MAPTILER_KEY` in `apps/web/.env` and `EXPO_PUBLIC_MAPTILER_KEY` in `apps/native/.env`), and `AUTH_DISABLED=1` uncommented in `apps/web/.env` to skip magic-link auth during development. Everything else works with the defaults. The web app's basemap styles are committed in `apps/web/src/lib/map-styles/`, so any key gets the same look.

## Architecture

The overall structure is as follows:

```
apps/
  web/       TanStack Start (admin UI, oRPC API, system orchestrator)
  native/    Expo/React Native (mobile canvassing app)
  data/      FastAPI + DuckDB (voter file processing, geocoding, search indexing)

packages/
  db/        Drizzle schema + Postgres client
```

We leverage a two database design to get the best of both where needed:

- **Postgres** (via Drizzle) — operational data: users, campaigns, segments, zone groups, turfs, canvass results
- **DuckLake** (via DuckDB) — analytical columnar data: voter files, persons, buildings, doors

## Development

Start all services by calling:

```bash
pnpm dev
```

This starts:

- `db` — Postgres via Docker Compose (port 5432), skipped when `DATABASE_URL` points elsewhere
- `web` — TanStack Start admin UI and oRPC API (port 3000)
- `native` — Expo web preview of the mobile app (port 8081)
- `data` — FastAPI data service (including DuckDB/DuckLake) (port 8000)
- `search` — Quickwit search engine (port 7280)

The first time you run `dev`, the web server automatically pushes the Drizzle schema and seeds reference tables plus two dev organizations, an admin user, and sample scripts once Postgres is up. It seeds no voter data.

To use an already-running Postgres instead of Docker, set the same `DATABASE_URL` in `apps/web/.env`, `apps/data/.env`, and `packages/db/.env` (any host and port). Dev scripts wait on that URL and skip starting Compose.

You can also start individual services with the following commands:

```bash
pnpm dev:web
pnpm dev:data
pnpm dev:search
pnpm dev:native
pnpm dev:ios
```

The `dev:ios` command is required to build and connect to the native app for iOS, but once it's been built, if you just run `dev:native` it should automatically bundle and connect to the latest version.

## Importing voter data

Voter files or other sources of voter data are imported through the admin UI, in development as well as production. When importing a dataset you upload each file, or give an http(s) link to it or a local path on the machine running the data service (relative paths resolve from `apps/data`). Uploads go to the deployment's bucket, or to a temporary directory in development, and are removed once the import has read them. The import geocodes the file, builds its boundaries, and indexes it for search. A first import on a fresh machine also downloads TIGER and OSM reference data, which takes extra time depending on download speeds.

## Testing

### Unit tests

Run the unit tests with:

```bash
pnpm test
```

And run the type checks and linters with:

```bash
pnpm check
```

## Database commands

These subcommands help manage data lifecycle during testing:

```bash
pnpm db:push     # push drizzle schema to the dev Postgres
pnpm db:mock     # dev orgs, admin user, sample scripts
pnpm db:clear    # wipe the dev Postgres (drops the Docker volume)
pnpm data:clear  # wipe DuckLake + local turf blobs
pnpm clear       # wipe everything (Postgres + DuckLake + turf blobs)
```
