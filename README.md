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
│   ├── dummy_generator.py # Synthetic baseline noise & pulse generator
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

### Dummy Mode — Synthetic Signal Generation

Generates continuous baseline geophone noise and periodically injects synthetic high-vibration events:

```bash
python sender/sender.py --mode dummy \
  --api-url http://127.0.0.1:8001 \
  --device-id sensor-01 \
  --event-every 30 \
  --event-amplitude 80 \
  --event-duration 2
```

- `--event-every 30`: Injects a synthetic anomaly event every 30 seconds (omit for baseline noise only).
- `--event-amplitude`: Amplitude multiplier for synthetic event peaks (default: `80.0`).
- `--event-duration`: Duration of the synthetic pulse in seconds (default: `2.0`).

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
| `--mode` | Simulation mode: `dummy` or `csv` (required) | — |
| `--api-url` | Base URL of Django server (e.g. `http://127.0.0.1:8001`) | Required |
| `--device-id` | Device identifier string | Required |
| `--location-id` | Optional integer location ID | `None` |
| `--rate-hz` | Sampling frequency in Hz | `194.0` |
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
