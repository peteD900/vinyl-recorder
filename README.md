# Vinyl Collection Manager

Personal web app to catalogue vinyl records and manage a wishlist.

Albums are searched via the public MusicBrainz API (no API key required) using
deduplicated release-groups. Cover art comes from the Cover Art Archive
(`front-500`), and tracklists are fetched directly from MusicBrainz release
lookups (`?inc=recordings`). Data is stored in a local SQLite file.

## Requirements

- Python 3.12+ (or Docker)
- Optional: VPS with Nginx / Nginx Proxy Manager

## Setup

1. Clone the repo
   ```
   git clone https://github.com/peteD900/vinyl-recorder.git
   cd vinyl-recorder
   ```

2. Create a `.env` file:
   ```
   APP_ENV=test
   ADMIN_PASSWORD=your-password
   SECRET_KEY=your-secret-key
   ```

   `APP_ENV=test` uses a separate SQLite DB file from prod so local experiments
   never touch real data.

## Run Locally

Docker:
```
docker compose up
```

Web UI: http://localhost:8001 (Admin Studio at `/admin`)

Without Docker:
```
uv sync
uvicorn vinyl_recorder.web_app:app --reload --port 8001
```

## Production (VPS)

```
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

Use Nginx / Nginx Proxy Manager to forward traffic to the `vinyl-web` container
(port 8000) and enable SSL.

## Features

- Public vinyl gallery at `/` with search and sorting
- Password-protected Admin Studio at `/admin`:
  - **Add Album**: search MusicBrainz release-groups by artist / album title, view cover art and "Already owned" badges, fetch real tracklists via `?inc=recordings`, edit metadata/cover URL override, and save
  - **Wishlist**: maintain a `to_buy` list; purchased items are automatically removed when added to the collection
  - **Clean Duplicates**: scan and remove redundant duplicate records

## Environments

| APP_ENV | DB file |
|---------|---------|
| prod    | `data/vinyl_collection.db` |
| test    | `data/vinyl_collection_test.db` |

The prod DB is tracked in git; the test DB is gitignored.
