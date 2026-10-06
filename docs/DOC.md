# GeoSensor Technical Documentation

## Project Overview
GeoSensor is a real-time vibration monitoring platform. It consists of a Django backend for data ingestion and analysis, a React frontend for visualization, and a Python-based simulator for generating or replaying sensor data.

**Units**: every voltage value in this system — `threshold`, `value`, and each sample's `v` — is in **millivolts (mV)**. The dummy generator and CSV replay were both recalibrated against real recorded geophone CSVs: a baseline noise floor of ~1.2mV, with occasional impact events peaking around 50-120mV.

---

## 1. Backend (`geosensor/`)

### `geosensor/views.py`
Contains the request handlers for the application.

- **`ingest_view(request)`**
  - Handles data ingestion from physical or simulated devices.
  - Supports `POST` requests with JSON payloads containing `device_id`, `samples`, and optional `threshold`.
  - Performs simple peak detection: flags anomalies if voltage exceeds the specified `threshold` (default: 50.0).
- **`frontend_view(request)`**
  - Serves the compiled React frontend (`index.html`).
  - Returns a JSON status message if the frontend is not built.
- **`serve_dist_file(request, path)`**
  - Serves static assets (JS, CSS, images) from the `frontend/dist` directory.
  - Includes security checks to ensure files are served only from the allowed directory.
  - Automatically detects and sets the correct `Content-Type`.

### `geosensor/urls.py`
Defines the routing for the application, mapping URLs to the views defined in `views.py`.

- **`/admin/`**: Django administrative interface.
- **`/`**: The main frontend dashboard.
- **`/api/live/ingest/`**: The primary endpoint for streaming sensor data.
- **`/api/v1/ingest`**: Legacy or alternative ingestion endpoint.
- **Static Asset Routes**: Regex-based routing for serving built frontend assets.

### `geosensor/tests.py`
Contains integration and unit tests for the backend.

- **`IngestEndpointTests(TestCase)`**
  - `setUp()`: Initializes the test client.
  - `test_live_ingest_get()`: Verifies GET request availability.
  - `test_live_ingest_post()`: Tests sample data ingestion and peak detection.
  - `test_v1_ingest_post()`: Tests alternative endpoint compatibility.
  - `test_frontend_dist_static_serving()`: Verifies that static assets and the root page are accessible.

---

## 2. Sender (`sender/`)

### `sender/sender.py`
The main CLI entry point for simulating a geophone.

- **`parse_args()`**: Parses command-line arguments for both dummy and CSV replay modes.
- **`send_batch(session, api_url, api_key, device_id, location_id, samples)`**: Sends a batch of samples to the API via POST.
- **`_report(result, batch_len)`**: Prints the API response and detected events to the console.
- **`run_dummy(args, session)`**: Orchestrates synthetic data generation and streaming.
- **`run_csv(args, session)`**: Orchestrates CSV file loading and replaying.
- **`main()`**: The script's entry point, dispatching to the selected mode.

### `sender/dummy_generator.py`
Simulated logger stream driven by the fitted models in `sender/event_models.json`. Values
are whole ADC codes (1 count = 0.256 V / 32767 = 7.8 uV), clipped at full scale, and
returned in mV (default) or V. The quiet baseline is ~1 count RMS (~8 uV), with the slow
level wander of the real site. Timestamps follow the logger's measured spacing (~193 Hz on
average). An earlier note here put the baseline at 1.2 mV and impacts at 50-120 mV; that
read ADC counts as millivolts. Real impacts are about 0.1-2 mV.

- **`DummyGenerator` (Class)**
  - `__init__(start_ms, sample_rate_hz=None, baseline_rms=None, seed=None, model=None, units='mV')`: `sample_rate_hz` forces a fixed rate instead of the logger's timing.
  - `trigger_event(event_type='random', gain=1.0, duration_s=None, allowed=None, amplitude_multiplier=80.0)`: Starts an event on the next sample and returns its description (type, label, start/end ms, peak). Types: `natural_rockfall`, `block_fall`, `blast`, `residual_scaling`, `crew_activity`, `footsteps`, `train_passage`, `random`, or the legacy `pulse`.
  - `next_batch(n_samples)` / `next_sample()`: `(t_ms, value)` samples. `next_batch_counts(n)` returns numpy arrays of times and ADC codes.
  - `injected`: every event injected so far (used for export labels).

### `sender/event_synth.py`
Synthesis from the fitted models. Each event type is an episode of sub-events: AR-filtered
noise under the class's peak-aligned envelope, scaled to a peak drawn from the class's
log-normal distribution. `train_passage` is a rail-physics model: axle impacts at the
consist's speed and axle spacing, over rolling noise that swells on approach.

### `sender/train_event_models.py`
Fits `event_models.json` from the training windows in `event_catalog.json`, reading only
those windows of the recorded CSVs. `--plot` writes a recorded-vs-synthetic comparison.

### `sender/csv_replay.py`
Logic for replaying historical CSV data as a live stream. The source CSVs store `voltage`
in volts; `load_csv_samples` now converts to millivolts on load so replayed data matches
the same unit as the dummy generator and the ingestion API.

- **`load_csv_samples(path)`**: Parses a single CSV file into a list of (timestamp, voltage_mv) tuples.
- **`CsvReplaySource` (Class)**
  - `__init__(paths, speed)`: Loads and sorts samples from one or more files.
  - `rebase(now_ms)`: Synchronizes historical timestamps to the current wall-clock time.
  - `next_batch(n_samples)`: Returns a batch of samples with timestamps adjusted for playback speed and start time.
  - `exhausted()`: Returns `True` if all samples have been processed.

---

## 3. Frontend (`frontend/src/`)

### `frontend/src/App.jsx`
The primary React component managing the dashboard UI and state.

- **`App()` (Component)**
  - Manages states for logs, connection, generator status, CSV uploads, and chart data. All voltage values are in millivolts (mV).
  - **Configurations**: `Device ID`, `Location ID`, `Anomaly Threshold (mV)`, `Sample Rate`, `Baseline Noise (mV)`, `Event Amplitude (x)`, `Event Every (s)`, and `Chart Points`.
  - `addLog(message, type)`: Updates the activity console.
  - `addDataPoint(value)`: Updates the real-time line chart (auto-scaling y-axis, labeled in mV).
  - `sendDataToEndpoint(payload, sourceName)`: Delivers browser-generated or replayed data to the backend, including configuration parameters like `threshold`.
  - `handleToggleConnection()`: Connects or disconnects the dashboard from the ingestion API.
  - `handleToggleDummy(forceStop)` / `handleTriggerEvent()`: Starts/stops the browser-based generator, which now mirrors `dummy_generator.py`'s model — Gaussian baseline noise (mV) plus decaying-envelope impact events, auto-triggered periodically or fired manually via the "Trigger Event" button.
  - `handleToggleCsv(forceStop)`: Starts or stops the local CSV file replayer, which rebases the file's real timestamps onto "now" (mirroring `csv_replay.py`) instead of stepping through rows on a fixed timer.
  - `handleFileUpload(e)`: Parses the uploaded CSV's `voltage` column specifically (previously it could match `raw` instead, and discarded the sign via `Math.abs`), converts volts to millivolts, and keeps each row's real timestamp for accurate replay timing.

### `frontend/src/main.jsx`
The entry point for the React application, mounting the `App` component to the DOM.

### `frontend/vite.config.js`
Configuration for the Vite build tool, including plugins for React and Tailwind CSS.

---

## 4. Configuration and Deployment

### `geosensor/settings.py`
Global settings for the Django project, including database configuration, installed apps, and static file paths.

### `geosensor/asgi.py` & `geosensor/wsgi.py`
Standard Django deployment entry points for ASGI and WSGI servers.

### `manage.py`
Standard Django management script.

- **`main()`**: Sets up environment variables and executes Django administrative commands (e.g., `runserver`, `test`, `migrate`).