# geophone-sender

Simulates a live geophone. Runs independently of the Django/React project —
put this folder anywhere, including on a different machine than the server.

## Setup

```
pip install -r requirements.txt
```

## Before you run it: the server needs to be reachable

By default `manage.py runserver` only listens on `127.0.0.1`, which refuses
connections from other machines. If the sender is running on a different
computer than the Django server, start the server with:

```
python manage.py runserver 0.0.0.0:8000
```

then use that machine's LAN IP (e.g. `192.168.1.20`), not `127.0.0.1`, as
`--api-url` below. If the sender runs on the *same* machine as the server,
`http://127.0.0.1:8000` is fine as-is.

## Dummy mode — generate synthetic data

Sends continuous baseline noise, with an optional periodic synthetic event
injected so you can see the detector and predictions actually trigger:

```
python sender.py --mode dummy \
  --api-url http://127.0.0.1:8000 \
  --device-id laptop-1 \
  --event-every 30 \
  --event-amplitude 80 \
  --event-duration 2
```

Runs until you press Ctrl+C. `--event-every 30` injects a synthetic event
roughly every 30 seconds; leave it out for pure quiet baseline.

## CSV mode — replay real recordings

Replays existing per-minute CSVs (the same `timestamp,raw,voltage` format
the real sensor produces) as if they were arriving live right now:

```
python sender.py --mode csv \
  --folder ./sample_csvs \
  --api-url http://127.0.0.1:8000 \
  --device-id laptop-1 \
  --speed 4
```

`--file path/to/one.csv` replays a single file instead of a folder.
`--speed` is a playback multiplier — `4` replays four times faster than the
original recording, `1` replays at real time. Stops automatically once every
sample has been sent.

## Options common to both modes

| Flag | Meaning |
|---|---|
| `--device-id` | Identifies this sender's stream; the frontend polls by this id. Any string, just keep it consistent between runs you want treated as one continuous stream. |
| `--location-id` | Optional numeric id of an existing `Location`, from `/api/locations/`. |
| `--api-key` | Only needed if the server has `LIVE_INGEST_API_KEY` set. |
| `--rate-hz` | Samples per second (default 194, matching the real sensor). |
| `--batch-seconds` | How much data to bundle into each request (default 1s). |

## What you'll see

Each sent batch prints a line like:

```
sent 194 samples (batch 42)
```

and when the server's rolling detector flags something:

```
sent 194 samples (batch 61), 1 event(s) detected
  -> event 1727000030120-1727000032050ms, score 9.3, predicted: Natural Rockfall (74%)
```

If no classifier has been trained yet, `predicted` will show `unclassified`
— that's expected; the detector still flags the event, it just has no
trained model yet to label it with.
