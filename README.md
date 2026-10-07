---
title: GeoSensor
emoji: 📡
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
---

# GeoSensor

GeoSensor is a real-time geophone vibration monitoring, simulation, and data ingestion platform. It provides an end-to-end pipeline consisting of a Django ingestion and anomaly-detection backend, an interactive React single-page dashboard with real-time waveform visualization, and a versatile Python sender CLI for synthetic noise generation and historical CSV recording replay.

---

## Architecture Overview

- **Backend (`geosensor/`)**: Built with Django. Provides high-throughput streaming ingest endpoints (`/api/live/ingest/` and `/api/v1/ingest`), performs peak vibration anomaly detection, and serves the pre-built React frontend directly.
- **Frontend (`frontend/`)**: Modern web UI built with React 19, Vite, Tailwind CSS, Chart.js (`react-chartjs-2`), and Lucide icons. Features real-time waveform telemetry charting, client-side synthetic generators, CSV file stream replayers, and a live activity console.
- **Standalone Sender (`sender/`)**: Independent Python CLI tool (`sender.py`) that simulates live hardware sensors by streaming batches of timestamped voltage readings over HTTP to the backend server.

---

## Project Structure

```text
GeoSensor/
├── geosensor/           # Django backend (API, routing, views, tests)
│   ├── settings.py
│   ├── urls.py
│   ├── views.py
│   └── tests.py
├── frontend/            # React + Vite + Tailwind CSS dashboard
│   ├── src/             # Frontend source code (App.jsx, components)
│   ├── dist/            # Built production distribution served by Django
│   └── package.json
├── sender/              # Standalone geophone stream simulator
│   ├── sender.py        # Main sender CLI entry point
│   ├── dummy_generator.py # Simulated logger stream (timing, ADC, noise, events)
│   ├── event_synth.py   # Event synthesis from the fitted models
│   ├── train_event_models.py # Fits event_models.json from recorded CSVs
│   ├── event_catalog.json # Training windows matched to the field log
│   ├── event_models.json  # Fitted models loaded at runtime
│   └── csv_replay.py    # Historical CSV file & folder replay parser
├── manage.py            # Django management CLI
├── requirements.txt     # Python backend and sender dependencies
└── package.json         # Root scripts for frontend build/dev
```

---

## Prerequisites

- **Python**: 3.10+
- **Node.js**: 18+ and `npm` (required only if modifying/rebuilding the frontend)

---

## Installation & Setup

### 1. Python Environment & Dependencies

Install the required Python packages:

```bash
pip install -r requirements.txt
```

### 2. Running the Backend Server

To start the Django server:

```bash
python manage.py runserver 0.0.0.0:8001
```

> **Note on Network Access:** Binding to `0.0.0.0:8001` allows the server to accept connections from external devices or other computers on your local network (e.g. `http://192.168.1.X:8001`). If running locally on the same machine, `http://127.0.0.1:8001` can be used.

### 3. Accessing the Dashboard

Once the backend is running, open your web browser and navigate to:

```text
http://localhost:8001/
```

The Django server will automatically serve the built frontend application from `frontend/dist`.

---

## Sensor Twin Dashboard

The dashboard is a digital twin of the SNL097.560km rail-side geophone logger. The virtual sensor runs inside the Django process (`geosensor/twin.py`), so it keeps streaming if the browser is closed; the page shows what it sees and drives it.

- **Live synthesis**: the logger's stream generated in real time from the fitted models in `sender/` (uneven 5-6 ms sample spacing, ~1 ADC count of noise, whole ADC codes on the ±256 mV range).
- **Replay recordings**: pick any number of field CSVs from `GEOSENSOR_DATA_DIR`, or drop your own onto the panel, and they play back to back on the logger's own timing at 0.25x-30x. Files that the field log places an event in are tagged, and **Field-log events** selects the files around a logged event in one click. Gaps between files from different days are closed up; the panel shows the original logger clock. When signed in through GeoPhone, the recordings stored in GeoPhone's database (the stations you have access to) are listed too, on each station's own clock and named like the logger's CSVs; they are fetched one minute-long batch at a time while they play.
- **Event injector**: fire rockfall, block fall, blast, scaling, crew activity, footsteps or a train passage into either stream, with a distance gain, or schedule random ones.
- **Scope and spectrogram**: the waveform (min/max per pixel, so no spike is lost) with injected events shaded and trigger detections marked, and a spectrogram with the newest spectrum beside it.
- **Uplink**: set the destination (GeoPhone's `http://<desktop-ip>:8000/api/live/ingest/`) and the twin forwards its batches there. The `X-Device-Key` header comes from `LIVE_INGEST_API_KEY` in the server's `.env` and is never sent to the browser. Leave it blank to run locally only.

Settings, all optional, in the project's `.env`:

| Variable | Meaning | Default |
|---|---|---|
| `LIVE_INGEST_API_KEY` | Shared device key: required on this server's ingest, and sent by the twin | unset (no key) |
| `GEOSENSOR_DATA_DIR` | Folder of field CSVs offered for replay | `D:\Geophone Project\Geophone Data` |
| `GEOSENSOR_UPLOAD_DIR` | Where CSVs dropped on the dashboard are kept | `uploads/` |
| `GEOSENSOR_DESTINATION` | Destination ingest URL to start with | blank, or GeoPhone's ingest when `GEOPHONE_URL` is set |
| `GEOPHONE_URL` | GeoPhone's base URL (where `/api/...` lives). Turns on sign-in through GeoPhone and its sensor list | blank (local mode, no sign-in) |
| `GOOGLE_CLIENT_ID` | Google OAuth client ID; must be the same one GeoPhone uses | blank |
| `GEOSENSOR_MAX_SENSORS` | Sensors (registered plus test streams) one server runs at once | `12` |
| `GEOSENSOR_FIELD_LOG_STATION` | GeoPhone station whose stored recordings get the field-log event tags | `SNL` |
| `GEOSENSOR_REQUIRE_SIGN_IN` | Refuse everyone when `GEOPHONE_URL` is missing, instead of running open (set in the Docker image) | `False` |
| `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_HTTPS`, `DJANGO_CSRF_TRUSTED_ORIGINS` | Deployment settings (see below) | development defaults |

### Sensors, sign-in and control

With `GEOPHONE_URL` set, the dashboard opens on a Google sign-in. The token goes to GeoPhone's `/api/auth/google/`, so only people GeoPhone grants access get in; GeoSensor keeps no user list and holds the GeoPhone session on the server only. The sensor bar lists the registered GeoPhone sensors that person may see (`/api/live/sensors/`), plus any **test streams** added for parallel runs.

Anyone signed in can watch any sensor they can see. To change anything they press **Take control**; while they hold it, everyone else sees "Watching, controlled by …" and the controls are disabled. Control lapses a minute after its holder stops polling (closing the tab is enough), and the stream keeps running for the next person to take over. On a phone the waveform stays pinned at the top while you scroll to the event buttons.

---

## Deploying to Hugging Face Spaces

The repo is a ready Docker Space: the front matter at the top of this README sets `sdk: docker` and `app_port: 7860`, and the `Dockerfile` builds the dashboard and runs Django under gunicorn with **one worker process** (the sensors live in its memory).

1. Create a Docker Space and push this repo to it.
2. In the Space's settings, add these secrets/variables:
   - `GEOPHONE_URL`: e.g. `https://yourdomain.com`
   - `GOOGLE_CLIENT_ID`: the same client ID GeoPhone uses
   - `DJANGO_SECRET_KEY`: `python -c "import secrets; print(secrets.token_urlsafe(50))"`
   - `DJANGO_CSRF_TRUSTED_ORIGINS`: `https://<owner>-<space>.hf.space`
   - optionally `GEOSENSOR_DESTINATION` and `LIVE_INGEST_API_KEY`
3. In Google Cloud Console, add `https://<owner>-<space>.hf.space` to the OAuth client's authorized JavaScript origins.

The Space's disk is wiped on restart, so uploaded CSVs don't persist there, and the local field-data folder doesn't exist. If Google sign-in is blocked inside the huggingface.co page frame, the login screen links to the app in its own tab.

Check the image locally (`DJANGO_HTTPS=False` because there's no HTTPS proxy in front):

```bash
docker build -t geosensor .
docker run -p 7860:7860 -e DJANGO_HTTPS=False -e GEOPHONE_URL=... -e GOOGLE_CLIENT_ID=... geosensor
```

---

## Frontend Development (Optional)

If you wish to develop or modify the React dashboard:

```bash
# Install frontend dependencies
npm --prefix frontend install

# Start Vite live-reload dev server (port 5173; proxies /api to Django on 8001)
npm run dev

# Build production bundle into frontend/dist
npm run build
```

---

## Python Sender Simulator (`sender/sender.py`)

The sender can run locally or on a separate machine to stream telemetry into the backend.

### Dummy Mode — Realistic Simulated Geophone

Streams data that behaves like the real rail-side logger, with events modelled on recordings from the SNL097.560km site (August 2026):

```bash
python sender/sender.py --mode dummy   --api-url http://127.0.0.1:8001   --device-id sensor-01   --event-every 30

# Only some event types, twice as strong as recorded
python sender/sender.py --mode dummy --api-url http://127.0.0.1:8001 --device-id sensor-01   --event-every 20 --event-types natural_rockfall,footsteps,train_passage --event-gain 2

# What can be simulated
python sender/sender.py --list-events
```

What the stream mimics:
- **Timing**: the logger's real sample spacing (mostly 5–6 ms, ~193 Hz on average, with occasional dropouts), in whole milliseconds.
- **Values**: integer ADC codes from an ADS1115 at ±0.256 V (1 count = 7.8 µV), clipped at full scale. The quiet baseline is about 1 count RMS, and its level wanders slowly as it does in the field.
- **Events**:

| Type | GeoPhone label | Recorded examples | Typical peak |
|---|---|---|---|
| `natural_rockfall` | Natural Rockfall | 67 impacts | 0.2 mV |
| `residual_scaling` | Residual Scaling | 850 bursts (60–80 Hz scaling bars) | 0.3 mV |
| `crew_activity` | Crew Activity | 900 knocks/bursts at the sensor | 1 mV |
| `footsteps` | Footstep / foot traffic | 112 steps | 2 mV |
| `block_fall` | Block Removal | 1 (15 m³ block, 4 Aug) | 20 mV |
| `blast` | Block Removal | 2 (5 and 6 Aug) | 140 mV, up to the 256 mV limit |
| `train_passage` | Train passage | none: rail-physics model | often clips |

Flags:
- `--event-every`: seconds between events, on average (±50% jitter; omit for baseline only).
- `--event-types`: a comma-separated list, `random` (the default weighted mix), or `pulse` (the original white-noise burst, still controlled by `--event-amplitude` and `--event-duration`).
- `--event-gain`: scales event amplitudes (1 = as recorded).
- `--episode-seconds`: length of episodic events (footsteps, scaling, crew activity).
- `--units`: `mV` (default) or `V` (the unit of the recorded CSVs).
- `--seed`: reproducible output.
- `--rate-hz`: forces a fixed rate instead of the logger's timing.

> Real events are small. Rock impacts are tenths of a millivolt, so a fixed threshold of tens of millivolts misses them; this repo's endpoint and the twin trigger at 0.1 mV by default. GeoPhone's live detector scores relative to the rolling baseline and does not.

### Export Mode — Labelled Synthetic CSVs

Writes the same simulated stream as one-minute logger CSVs (`timestamp,raw,voltage`, named like the logger's files), plus `labels.csv` with the type, time span and peak of every injected event. Use these to test triage and classifiers against known answers:

```bash
python sender/sender.py --mode export --out-dir ./synthetic --minutes 60   --event-every 45 --start 2026-08-02T10:00:00 --seed 1
```

### How the Models Are Trained

`sender/event_models.json` is fitted by `sender/train_event_models.py` from the training windows in `sender/event_catalog.json`. Those windows are matched by hand to the field log, and reading only them keeps the run to about 15 s rather than the whole month of data. For each class it fits:
- the spectrum, as an autoregressive filter
- the peak-aligned envelope (rise and decay shapes and times)
- the peak-amplitude distribution
- the episode structure: length, gaps between parts, and how the parts compare to the strongest one

It also fits the logger's timing and the baseline noise. To refit, or to add windows as more events are logged:

```bash
pip install pandas matplotlib   # training only
python sender/train_event_models.py --data "D:/Geophone Project/Geophone Data" --plot fit_check.png
```

`--plot` draws a recorded and a synthetic example of each class, with both spectra. Trains are not fitted, because the line was closed while the sensor recorded. Their parameters (speed, consist, axle spacing, amplitude) live in `TRAIN_PASSAGE` in the training script.

Tests: `python -m unittest discover -s sender`.

### CSV Mode — Historical Data Replay

Replays recorded CSV sensor files (with `timestamp,raw,voltage` columns) as a live stream:

```bash
# Replay an entire folder of CSV files in chronological order
python sender/sender.py --mode csv \
  --folder ./sample_csvs \
  --api-url http://127.0.0.1:8001 \
  --device-id sensor-01 \
  --speed 2

# Or replay a single CSV file
python sender/sender.py --mode csv \
  --file path/to/sample.csv \
  --api-url http://127.0.0.1:8001 \
  --device-id sensor-01 \
  --speed 1
```

- `--speed`: Playback speed multiplier (`1.0` = real-time, `2.0` = 2x speed, `4.0` = 4x speed).

### Common Sender CLI Flags

| Parameter | Description | Default |
|---|---|---|
| `--mode` | `dummy`, `csv` or `export` (required unless `--list-events`) | — |
| `--api-url` | Base URL of Django server (e.g. `http://127.0.0.1:8001`) | Required |
| `--device-id` | Device identifier string | Required |
| `--location-id` | Optional integer location ID | `None` |
| `--rate-hz` | Force a fixed sampling rate in Hz | the logger's measured timing |
| `--batch-seconds` | Batch duration sent per HTTP request | `1.0` |
| `--api-key` | Optional `X-Device-Key` header authentication | `None` |

---

## Ingestion API Reference

### `POST /api/live/ingest/` (or `/api/v1/ingest`)

Receives batch readings from physical devices or software simulators. When `LIVE_INGEST_API_KEY` is set, the request must carry it in an `X-Device-Key` header or it gets a `401`. Samples above `threshold` (mV, default `0.1`) are grouped into one event while they keep arriving within a second of each other.

#### Request Payload
```json
{
  "device_id": "sensor-01",
  "location_id": 10,
  "samples": [
    { "t": 1727000000000.0, "v": 0.008 },
    { "t": 1727000000005.1, "v": 0.85 }
  ]
}
```

#### Response Payload
```json
{
  "status": "success",
  "batch_id": 42,
  "device_id": "sensor-01",
  "received_samples": 2,
  "events": [
    {
      "start_time": 1727000000005.1,
      "end_time": 1727000000005.1,
      "peak_score": 0.85,
      "predicted_label": "High Vibration Anomaly",
      "predicted_confidence": 0.88
    }
  ]
}
```

---

## Running Tests

Run backend unit and integration tests:

```bash
python manage.py test
```
