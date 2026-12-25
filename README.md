# ABB PanelSight

Create Golden References in Inspection Setup, inspect manufactured panel verticals, and explore stored comparison results.

## Start locally

Use Python 3.11 or newer.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# Set ABBY_API_KEY in .env before generating references.
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Open http://127.0.0.1:8000/. The page opens directly. This prototype has no authentication or authorization. Keep it on loopback unless you explicitly intend to share it on a trusted LAN.

## Start on a trusted LAN

Double-click `Start PanelSight LAN.bat` after the existing Python environment and database have been set up. Open a displayed LAN URL on the tablet. The launcher does not install packages, migrate the database or change `.env`. See [LAN deployment](docs/lan-deployment.md) for requirements, validation and limitations.

## ABBY configuration

Copy `.env.example` to `.env` and set `ABBY_API_KEY` privately. Environment variables override the file. The default model is `gemini-3.8-flash` and can be changed with `ABBY_MODEL`. The reference client uses the OpenAI-compatible chat completions endpoint and raw base64 file parts. JSON object mode is enabled by default. Strict JSON schema and reasoning effort remain opt-in until the gateway confirms support. No explicit cache endpoint is assumed. Provider-reported cached tokens are recorded when present.

`ABBY_MAX_CONCURRENCY` defaults to 3 per batch. Timeouts, retry limits, TLS verification, the corporate CA bundle, image size limits and the model are configurable in the example file. Leave TLS verification enabled. `MAX_LONG_SIDE` controls primary image resizing. Targeted verification uses source-resolution regions subject to its bounded size limits.

An explicitly opted-in live smoke test sends the authorized image to ABBY.

```powershell
.\.venv\Scripts\python.exe manage.py abby_smoke_test --allow-live --image C:\path\to\authorized-crop.png
```

No live test was run during implementation. Automated tests use synthetic images and mocked HTTP responses only.

## Verification

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe manage.py test
```

Prepared images and jobs persist in SQLite and `media/`. The web process starts a worker after generation. Queued and expired jobs resume when the setup page or job status is requested. To process pending jobs independently, run `manage.py process_reference_queue`. A restarted job may repeat an in-flight provider request whose result was never committed. Completed images are retained and are not retried.

See [Inspection and Results](docs/inspection_results.md) for the workflow, implementation report, limitations and testing instructions. Setup notes remain in [inspection_setup.md](docs/inspection_setup.md).
