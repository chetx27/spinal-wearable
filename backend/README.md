# SpineSense backend — Phase 1

This is the first local ingestion slice: protocol-v2 CSV/CRC validation, a
loopback UDP receiver, session/consent metadata in SQLite, and immutable
Parquet packet chunks. It does not yet include firmware, BLE, replay analysis,
or the Studio frontend. It does not produce scientific metrics or findings.

## Run locally

Requires Python 3.11 or newer. From the repository root:

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -e './backend[dev]'
make dev
```

The API listens on `127.0.0.1:8000`; packet ingest listens on
`127.0.0.1:9000/udp`. Local state is stored in `./data/`. On first startup the
backend creates `data/api.token` with user-only file permissions. Use it as a
Bearer token for consent, session creation, and stop commands. Do not commit or
share this file. Storage directories must have mode `0700`; the server refuses
to loosen or silently change permissions on an existing directory.

The API exposes `/docs`, `/openapi.json`, `/health`, `/api/consents`,
`/api/sessions`, `/api/sessions/{session_id}`, `/api/sessions/{session_id}/stop`,
and `/ws/live`. Control endpoints require the generated token. The defaults
bind only to loopback; do not expose the service to a network without adding
transport security and access controls.

## Packet v2 wire format

One ASCII CSV record per UDP datagram, followed by a comma and eight
lowercase hexadecimal CRC-32 digits, then a newline. CRC uses CRC-32/ISO-HDLC
over the exact CSV bytes before the final comma. The ordered fields are:

`protocol_version,seq,t_us,accel_t_x,accel_t_y,accel_t_z,gyro_t_x,gyro_t_y,gyro_t_z,accel_l_x,accel_l_y,accel_l_z,gyro_l_x,gyro_l_y,gyro_l_z,pitch_t,pitch_l,delta_signed,delta_abs,delta0,excess,gate_elapsed_ms,state,alert,battery_mv,wifi_rssi,i2c_err_t,i2c_err_l,loop_jitter_us`

Raw accelerometer and gyro values are sensor counts. Angles are degrees;
`t_us` is device monotonic time in microseconds; `gate_elapsed_ms` and
`loop_jitter_us` are milliseconds and microseconds respectively. Sequence
numbers are unsigned 32-bit values and wrap naturally. `state` is one of
`BOOT`, `IDLE`, `CALIBRATING`, `MONITORING`, `ALERTING`, `COOLDOWN`, or
`SENSOR_FAULT`; `alert` is `0` or `1`.

The receiver rejects invalid CRCs and malformed values, identifies duplicates,
tracks sequence gaps and late recovery, estimates device/host clock offset,
and reports `STALE` if no live sample arrives for more than 300 ms. On a new
session it holds the live trace until the stream's timing is established; burst
backfill is still stored with freshness metadata but is not replayed to the
live view. The last valid clock context is recovered from Parquet after a
backend restart. UDP is best-effort: gaps are measured, and late packets can
repair the loss estimate, but packets lost in transit cannot be reconstructed
by this receiver.

Real session creation is intentionally blocked unless consent and the
firmware version/hash, filter parameters, calibration, placement, and analysis
version are supplied. Unknown hardware values must not be filled with guessed
defaults; once firmware and the calibration flow exist, the UI will capture
these fields before recording.

## Scope and open decisions

The firmware is not yet implemented or hardware-validated. Packet v2 currently
uses the agreed UDP-first path. BLE framing/MTU and the device GATT identifiers
must be specified before a BLE adapter can be safely connected. The buffer
duration, verified sensor mounting signs, and final consent/protocol wording
remain configurable decisions; no hardware orientation is assumed here.

All incoming samples are treated as real device data only when attached to a
real session with a matching recorded consent. Synthetic sessions are
separately tagged with their generator identity and are not included in any
aggregate by this Phase 1 slice. `spinesense.synthetic.v1` is a deterministic,
protocol-shaped generator for tests and local demos only; its output is not
device evidence or study data. The live trace and health messages include the
session's `data_origin` so the UI can display a `SYNTHETIC` badge.
