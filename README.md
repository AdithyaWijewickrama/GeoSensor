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

## Frontend Development (Optional)

If you wish to develop or modify the React dashboard:

```bash
# Install frontend dependencies
npm --prefix frontend install

# Start Vite live-reload dev server (runs on port 5173 by default)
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

> Real events are small. Rock impacts are tenths of a millivolt, so a fixed millivolt threshold such as this repo's demo endpoint's 50 mV will miss them. GeoPhone's live detector scores relative to the rolling baseline and does not.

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

Receives batch readings from physical devices or software simulators.

#### Request Payload
```json
{
  "device_id": "sensor-01",
  "location_id": 10,
  "samples": [
    { "t": 1727000000000.0, "v": 1.25 },
    { "t": 1727000000005.1, "v": 85.30 }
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
      "end_time": 1727000001005.1,
      "peak_score": 85.3,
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
