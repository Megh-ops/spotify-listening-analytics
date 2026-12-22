# Personal Listening Analytics

This project imports **Spotify-style streaming-history JSON** into a local DuckDB database, exposes privacy-conscious analytics through a small FastAPI backend, and provides a Streamlit dashboard with an optional conversational AI interface.

It does not accept every arbitrary JSON format. It recognizes common Spotify export field names and a few common alternatives. Unrecognized or unrelated JSON files produce an explicit error rather than being silently interpreted.

## What the pieces do

1. **Ingest script** reads JSON files from a folder and normalizes play events.
2. **DuckDB** stores the normalized local dataset.
3. **FastAPI** offers documented read-only endpoints for totals, top artists, country, device, and configured location periods. An optional Spotify Web API connection adds public artist and album artwork.
4. **Streamlit** displays the analytics with interactive charts and offers conversational questions about aggregate results.
5. **MCP server** separately exposes read-only tools for a compatible AI client. It cannot run arbitrary SQL or change your data.

Raw IP addresses are never stored in DuckDB or returned from the API. Country and device fields from the export remain available. Optional city-level IP lookup is disabled by default and only works with an explicit consent flag and a local GeoLite2 database; it does not send IP addresses to an online lookup service.

## 1. Set up Python

Open a terminal in this project folder. Use a virtual environment so the project's packages stay separate from the system Python.

Linux/macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Windows PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

In VS Code, choose this `.venv` as the Python interpreter, then restart the notebook kernel. Open `eda.ipynb` and run its cells from top to bottom. Its date-range display is in UTC. The location-period list in the notebook is editable; its labels are assigned by dates, not inferred from IP addresses.

## 2. Import somebody's Spotify history

Put the person's Spotify Extended Streaming History JSON files in a folder. The importer supports a JSON array of records, a single timestamped object, or an object containing a list under `items`, `data`, `events`, `streaming_history`, or `playbacks`.

The importer accepts common Spotify field variants such as `ts`/`endTime`, `ms_played`/`msPlayed`, and `master_metadata_track_name`/`trackName`. It includes track, episode, and audiobook events when a title or URI is present. It does not need the files to be named after your account or a specific year.

Timestamps with an explicit UTC offset are normalized to UTC. Timestamps without a timezone are treated as UTC by default; if the export documents another timezone, pass its IANA timezone name (for example `Asia/Kolkata`) using `--naive-timezone`.

Example:

```bash
python -m backend.ingest --input-dir /path/to/persons/spotify-json
```

Example for a timezone-naive export documented as India Standard Time:

```bash
python -m backend.ingest \
  --input-dir /path/to/spotify-json \
  --naive-timezone Asia/Kolkata
```

On Windows, use a quoted path if it contains spaces:

```powershell
python -m backend.ingest --input-dir "C:\Users\Name\Downloads\Spotify export"
```

The default database is `data/analytics.duckdb`. Each import replaces the previous dataset in that database, so use a separate `--db` path for each person:

```bash
python -m backend.ingest \
  --input-dir /path/to/another/person/export \
  --db data/another_person.duckdb
```

### Optional user-defined location periods

Copy `config/location_periods.example.json` to a private file such as `config/my_location_periods.json`, then replace the sample label and dates. The end date is inclusive.

```json
[
  {"location": "Home", "start": "2024-01-01", "end": "2024-08-31"},
  {"location": "University", "start": "2024-09-01", "end": "2026-06-30"}
]
```

Import with the mapping:

```bash
python -m backend.ingest \
  --input-dir /path/to/spotify-json \
  --location-periods config/my_location_periods.json
```

If no mapping is supplied, `location_period` remains empty. You can still analyze the country included in Spotify's export and the exported device/platform.

### Optional IP-derived city labels

Use this only when the person whose export is being processed explicitly consents. Obtain a GeoLite2 City `.mmdb` file under MaxMind's current terms, store it locally, and pass both the consent flag and database path:

```bash
python -m backend.ingest \
  --input-dir /path/to/spotify-json \
  --allow-ip-geolocation \
  --geoip-db /path/to/GeoLite2-City.mmdb
```

Lookup happens against that local database. The raw IP is neither persisted nor sent to a service. IP geolocation is approximate: VPNs, mobile carriers, and shared networks can make a city label incorrect. Without both options the importer does not read IP fields for geolocation, and `ip_city` remains empty.

## 3. Start the API

From the project folder:

```bash
uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

Binding to `127.0.0.1` keeps the API on this computer. Open `http://127.0.0.1:8000/docs` to explore its interactive API documentation.

Useful endpoints:

| Endpoint | Returns |
| --- | --- |
| `/api/v1/health` | API status and imported event count |
| `/api/v1/summary` | Event, artist, item and listening-hour totals |
| `/api/v1/analytics/yearly` | Annual listening totals |
| `/api/v1/analytics/top-artists?limit=20` | Top artists |
| `/api/v1/analytics/by-country` | Listening by export country |
| `/api/v1/analytics/by-device` | Listening by exported platform/device |
| `/api/v1/analytics/by-location-period` | Listening by configured date/location labels |
| `/api/v1/analytics/by-ip-city` | Coarse cities, only if local IP lookup was enabled |
| `/api/v1/spotify/enrichment?limit=8` | Optional public Spotify artist/album artwork |
| `/api/v1/events?limit=5000` | A paginated, IP-free event table |

Analytics endpoints accept optional inclusive `start_date` and `end_date` query parameters in `YYYY-MM-DD` form.

## Optional: add Spotify artwork

The dashboard can use Spotify's public catalog to show images and release dates for your most-listened-to artists and albums. This uses the **Client Credentials** flow: the backend identifies your developer app, not your Spotify account. It does not read your playlists or account data, and it does not need a Spotify login or user permissions.

1. Create a developer app in the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard).
2. Keep the app's client ID and client secret private. Add them to your local `.env` file (create it from `.env.example` if you do not already have one):

   ```dotenv
   SPOTIFY_CLIENT_ID=your_client_id
   SPOTIFY_CLIENT_SECRET=your_client_secret
   ```

   Do not paste these values into chat or commit `.env`. The backend keeps the secret server-side; it is never returned to the dashboard.
3. Stop and restart the API process. The dashboard will then show artwork for exact artist/album name matches and links back to Spotify. If credentials are absent, charts continue to work and the dashboard explains how to enable artwork.

The dashboard requests up to eight artist and eight album matches. Spotify responses are cached in API memory to reduce repeat requests; a rate limit is reported with Spotify's suggested wait time. The image URLs are served by Spotify, not downloaded or copied into the project.

## 4. Run the Streamlit dashboard and chat

The dashboard runs in your browser but the Python app runs on your computer. It reads aggregate data from the local API; it does not connect directly to DuckDB.

### Install and test Ollama (local, no API key)

This project uses Ollama's Anthropic-compatible local API. That lets the same safe tool-calling code work with a local model. Ollama must be installed and running on this computer.

1. Install Ollama for Linux from the [official Ollama download page](https://ollama.com/download).
2. In a terminal, confirm it is installed:

```bash
ollama --version
```

3. Download and run the instruction-tuned starter model:

```bash
ollama run qwen3:4b-instruct
```

This model download is about 2.5 GB. Your machine has integrated graphics, so it may run on the CPU and respond more slowly. This instruction-tuned variant is intended to give direct answers; the thinking-only `qwen3:4b` model can spend a long time reasoning before replying. Type a short prompt to check that it responds, then type `/bye` to exit the model chat.

Copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

Its default `AI_PROVIDER=ollama` and `OLLAMA_MODEL=qwen3:4b-instruct` select the local setup. No Anthropic API key is needed. Keep Ollama on `http://127.0.0.1:11434` to keep model requests on this computer.

### Optional: use Anthropic instead

If you prefer the hosted model, change `AI_PROVIDER=anthropic` in `.env`, add your key as `ANTHROPIC_API_KEY=...`, and optionally set `ANTHROPIC_MODEL`. Do not paste the key into chat or commit `.env`. Anthropic receives the question and aggregate analytics returned by the tools. Review its current API pricing, data handling, and account settings before use.

### Start the local API

In the first terminal, from the project folder:

```bash
.venv/bin/uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

Windows PowerShell:

```powershell
.\.venv\Scripts\uvicorn.exe backend.app:app --host 127.0.0.1 --port 8000
```

Leave this terminal open. It is the local service that reads the analytics database.

### Start the dashboard

In a second terminal:

```bash
.venv/bin/streamlit run frontend/app.py --server.address 127.0.0.1
```

Windows PowerShell:

```powershell
.\.venv\Scripts\streamlit.exe run frontend/app.py --server.address 127.0.0.1
```

Streamlit opens the dashboard in your browser. The dashboard shows summary cards, interactive annual and breakdown charts, and (if configured) Spotify artist/album artwork. Its sidebar can filter analytics by date.

The chat can answer questions such as “Who were my top artists last year?” It chooses from a small set of fixed, read-only analytics tools. It cannot send arbitrary SQL, alter the database, or retrieve raw event rows. With local Ollama, the question and tool results stay on the local machine. Country answers are based on Spotify's recorded connection country, which may be affected by VPN use.

## 5. Use the read-only MCP server

Keep the API running. In another terminal, launch the MCP server:

```bash
LISTENING_API_URL=http://127.0.0.1:8000 \
  .venv/bin/python -m mcp_server.server
```

For Windows PowerShell:

```powershell
$env:LISTENING_API_URL = "http://127.0.0.1:8000"
.\.venv\Scripts\python.exe -m mcp_server.server
```

Configure your MCP-compatible client to start that command as a **stdio** server. For VS Code, create `.vscode/mcp.json` with the Python executable and working project directory appropriate to your machine. The server provides read-only tools for a listening summary, top artists, country, device, configured location periods, and optional IP-derived city aggregates. It never accepts arbitrary SQL.

This repository includes a VS Code MCP configuration at `.vscode/mcp.json`. After selecting the project's `.venv` interpreter and starting the API, use **MCP: List Servers** in VS Code to start `listening-history`. If the Python executable path differs on your operating system, edit the `command` value.

## 6. Check the project

```bash
python -m unittest discover -s tests -v
```

The tests cover alternate Spotify field names, repeatable imports, location-period mapping, explicit consent for IP geolocation, and the chat's read-only tool allow-list.

## Privacy and sharing

- Keep raw JSON exports, database files, and per-person location mappings private.
- Use a separate database for each person's export.
- Do not commit raw exports, `.duckdb` databases, or private config files.
- The default API binds to localhost and returns no raw IP addresses.
- If you deploy the API, add authentication, HTTPS, access controls, and a retention plan before exposing personal history.
