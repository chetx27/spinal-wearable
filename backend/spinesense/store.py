"""SQLite metadata and immutable Parquet packet-chunk storage."""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import stat
import time
import uuid
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

import pyarrow as pa
import pyarrow.parquet as pq

from .packet_v2 import PacketV2
from .synthetic import GENERATOR_NAME

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_ulid() -> str:
    value = (int(time.time() * 1000) << 80) | int.from_bytes(
        secrets.token_bytes(10), "big"
    )
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[value & 31])
        value >>= 5
    return "".join(reversed(chars))


@dataclass(frozen=True, slots=True)
class ReceivedPacket:
    packet: PacketV2
    received_at_ns: int
    clock_offset_ns: int
    raw_datagram: bytes = b""
    ordering: str = "in_order"
    sample_age_ms: float | None = None
    live: bool = True


class Store:
    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir).expanduser().resolve()
        self._ensure_private_directory(self.data_dir, parents=True)
        self.packet_dir = self.data_dir / "packets"
        self._ensure_private_directory(self.packet_dir)
        self.database_path = self.data_dir / "spinesense.sqlite3"
        self._create_schema()

    @staticmethod
    def _ensure_private_directory(path: Path, parents: bool = False) -> None:
        path.mkdir(mode=0o700, parents=parents, exist_ok=True)
        if path.is_symlink() or not path.is_dir():
            raise ValueError(f"storage path must be a real directory: {path}")
        if stat.S_IMODE(path.stat().st_mode) & 0o077:
            raise PermissionError(
                f"storage directory must be private (mode 0700): {path}"
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.database_path, timeout=5)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 5000")
            with connection:
                yield connection

    def _create_schema(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS subjects (
                    subject_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL DEFAULT (
                        strftime('%Y-%m-%dT%H:%M:%fZ','now')
                    )
                );
                CREATE TABLE IF NOT EXISTS consents (
                    consent_id TEXT PRIMARY KEY,
                    subject_id TEXT NOT NULL REFERENCES subjects(subject_id),
                    protocol_version TEXT NOT NULL,
                    consented_at TEXT NOT NULL,
                    withdrawn_at TEXT
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    subject_id TEXT NOT NULL REFERENCES subjects(subject_id),
                    consent_id TEXT REFERENCES consents(consent_id),
                    protocol_version TEXT NOT NULL,
                    data_origin TEXT NOT NULL CHECK (
                        data_origin IN ('real', 'synthetic')
                    ),
                    synthetic_generator TEXT,
                    status TEXT NOT NULL CHECK (status IN ('active', 'stopped')),
                    started_at TEXT NOT NULL,
                    stopped_at TEXT,
                    firmware_version TEXT,
                    firmware_git_hash TEXT,
                    filter_parameters_json TEXT,
                    calibration_json TEXT,
                    placement_json TEXT,
                    analysis_version TEXT
                );
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS packet_chunks (
                    chunk_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL REFERENCES sessions(session_id),
                    relative_path TEXT NOT NULL UNIQUE,
                    seq_start INTEGER NOT NULL,
                    seq_end INTEGER NOT NULL,
                    sample_count INTEGER NOT NULL CHECK (sample_count > 0),
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS ingest_issues (
                    issue_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT REFERENCES sessions(session_id),
                    occurred_at TEXT NOT NULL,
                    category TEXT NOT NULL,
                    detail TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_started_at
                    ON sessions(started_at);
                CREATE INDEX IF NOT EXISTS idx_chunks_session
                    ON packet_chunks(session_id, created_at);
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(sessions)").fetchall()
            }
            provenance_columns = {
                "firmware_version": "TEXT",
                "firmware_git_hash": "TEXT",
                "filter_parameters_json": "TEXT",
                "calibration_json": "TEXT",
                "placement_json": "TEXT",
                "analysis_version": "TEXT",
            }
            for name, column_type in provenance_columns.items():
                if name not in columns:
                    connection.execute(
                        f"ALTER TABLE sessions ADD COLUMN {name} {column_type}"
                    )
            connection.execute(
                """INSERT OR IGNORE INTO schema_migrations(version, applied_at)
                   VALUES (1, ?)""",
                (self._utc_now(),),
            )
            if "synthetic_generator" not in columns:
                connection.execute(
                    "ALTER TABLE sessions ADD COLUMN synthetic_generator TEXT"
                )
            connection.execute(
                """INSERT OR IGNORE INTO schema_migrations(version, applied_at)
                   VALUES (2, ?)""",
                (self._utc_now(),),
            )

    def create_consent(self, subject_id: str, protocol_version: str) -> str:
        subject_id = self._required_text(subject_id, "subject_id")
        protocol_version = self._required_text(protocol_version, "protocol_version")
        consent_id = new_ulid()
        consented_at = self._utc_now()
        with self._connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO subjects(subject_id) VALUES (?)", (subject_id,)
            )
            connection.execute(
                """INSERT INTO consents
                   (consent_id, subject_id, protocol_version, consented_at)
                   VALUES (?, ?, ?, ?)""",
                (consent_id, subject_id, protocol_version, consented_at),
            )
        return consent_id

    def create_session(
        self,
        subject_id: str,
        protocol_version: str,
        consent_id: str | None,
        data_origin: str,
        firmware_version: str | None = None,
        firmware_git_hash: str | None = None,
        filter_parameters: dict[str, object] | None = None,
        calibration: dict[str, object] | None = None,
        placement: dict[str, object] | None = None,
        analysis_version: str | None = None,
        synthetic_generator: str | None = None,
    ) -> str:
        subject_id = self._required_text(subject_id, "subject_id")
        protocol_version = self._required_text(protocol_version, "protocol_version")
        if data_origin not in {"real", "synthetic"}:
            raise ValueError("data_origin must be 'real' or 'synthetic'")
        if data_origin == "real" and not consent_id:
            raise ValueError("real sessions require a recorded consent")
        if data_origin == "real" and (
            not firmware_version
            or not firmware_git_hash
            or not filter_parameters
            or not calibration
            or not placement
            or not analysis_version
        ):
            raise ValueError(
                "real sessions require firmware, filter, calibration, placement, "
                "and analysis provenance"
            )
        if data_origin == "synthetic" and synthetic_generator != GENERATOR_NAME:
            raise ValueError(
                f"synthetic sessions must name the generator {GENERATOR_NAME!r}"
            )
        if data_origin == "real" and synthetic_generator is not None:
            raise ValueError("real sessions cannot have a synthetic generator")

        session_id = new_ulid()
        started_at = self._utc_now()
        with self._connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO subjects(subject_id) VALUES (?)", (subject_id,)
            )
            if consent_id:
                consent = connection.execute(
                    """SELECT subject_id, protocol_version, withdrawn_at
                       FROM consents WHERE consent_id = ?""",
                    (consent_id,),
                ).fetchone()
                if (
                    consent is None
                    or consent["subject_id"] != subject_id
                    or consent["protocol_version"] != protocol_version
                    or consent["withdrawn_at"] is not None
                ):
                    raise ValueError(
                        "consent must be active and match subject and protocol"
                    )
            connection.execute(
                """INSERT INTO sessions
                   (session_id, subject_id, consent_id, protocol_version,
                    data_origin, synthetic_generator, status, started_at,
                    firmware_version, firmware_git_hash, filter_parameters_json,
                    calibration_json, placement_json, analysis_version)
                   VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?)""",
                (
                    session_id,
                    subject_id,
                    consent_id,
                    protocol_version,
                    data_origin,
                    synthetic_generator,
                    started_at,
                    firmware_version,
                    firmware_git_hash,
                    self._json_or_none(filter_parameters),
                    self._json_or_none(calibration),
                    self._json_or_none(placement),
                    analysis_version,
                ),
            )
        return session_id

    def stop_session(self, session_id: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                """UPDATE sessions SET status = 'stopped', stopped_at = ?
                   WHERE session_id = ? AND status = 'active'""",
                (self._utc_now(), session_id),
            )
        return cursor.rowcount == 1

    def get_session(self, session_id: str) -> dict[str, object] | None:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT session_id, subject_id, consent_id, protocol_version,
                          data_origin, synthetic_generator, status, started_at,
                          stopped_at,
                          firmware_version, firmware_git_hash,
                          filter_parameters_json, calibration_json, placement_json,
                          analysis_version
                   FROM sessions WHERE session_id = ?""",
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        session = dict(row)
        for field in ("filter_parameters", "calibration", "placement"):
            session[field] = json.loads(session.pop(f"{field}_json") or "null")
        return session

    def list_sessions(self) -> list[dict[str, object]]:
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT session_id, subject_id, consent_id, protocol_version,
                          data_origin, synthetic_generator, status, started_at,
                          stopped_at,
                          firmware_version, firmware_git_hash, analysis_version
                   FROM sessions ORDER BY started_at DESC"""
            ).fetchall()
        return [dict(row) for row in rows]

    def latest_packet_context(self, session_id: str) -> dict[str, int] | None:
        with self._connect() as connection:
            chunks = connection.execute(
                """SELECT relative_path FROM packet_chunks
                   WHERE session_id = ? ORDER BY created_at DESC""",
                (session_id,),
            ).fetchall()
        for chunk in chunks:
            path = self.data_dir / chunk["relative_path"]
            table = pq.read_table(
                path,
                columns=[
                    "seq",
                    "t_us",
                    "received_at_ns",
                    "clock_offset_ns",
                    "ordering",
                    "live",
                ],
            )
            live_rows = [
                row
                for row in table.to_pylist()
                if row["ordering"] == "in_order" and row["live"]
            ]
            if live_rows:
                latest = max(live_rows, key=lambda row: row["received_at_ns"])
                return {
                    "seq": latest["seq"],
                    "t_us": latest["t_us"],
                    "received_at_ns": latest["received_at_ns"],
                    "clock_offset_ns": latest["clock_offset_ns"],
                }
        return None

    def record_issue(
        self, session_id: str | None, category: str, detail: str
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO ingest_issues
                   (session_id, occurred_at, category, detail)
                   VALUES (?, ?, ?, ?)""",
                (session_id, self._utc_now(), category, detail[:1000]),
            )

    def write_packet_chunk(
        self, session_id: str, packets: Iterable[ReceivedPacket]
    ) -> Path | None:
        records = list(packets)
        if not records:
            return None
        session = self.get_session(session_id)
        if session is None or session["status"] != "active":
            raise ValueError("packet chunks can only be written to an active session")

        rows = []
        for record in records:
            packet = record.packet
            row = {
                name: (value.value if hasattr(value, "value") else value)
                for name, value in asdict(packet).items()
            }
            row["received_at_ns"] = record.received_at_ns
            row["clock_offset_ns"] = record.clock_offset_ns
            row["raw_datagram"] = record.raw_datagram
            row["ordering"] = record.ordering
            row["sample_age_ms"] = record.sample_age_ms
            row["live"] = record.live
            rows.append(row)

        table = pa.Table.from_pylist(rows)
        age_column = table.schema.get_field_index("sample_age_ms")
        table = table.set_column(
            age_column,
            "sample_age_ms",
            pa.array([row["sample_age_ms"] for row in rows], type=pa.float64()),
        )
        session_dir = self.packet_dir / session_id
        self._ensure_private_directory(session_dir)
        chunk_id = str(uuid.uuid4())
        seq_start = records[0].packet.seq
        seq_end = records[-1].packet.seq
        final_path = session_dir / f"chunk-{seq_start}-{seq_end}-{chunk_id}.parquet"
        temp_path = session_dir / f".{chunk_id}.tmp"

        fd = os.open(temp_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        linked = False
        indexed = False
        try:
            pq.write_table(table, temp_path, compression="zstd")
            with temp_path.open("rb") as file:
                os.fsync(file.fileno())
            os.link(temp_path, final_path)
            linked = True
            temp_path.unlink()
            dir_fd = os.open(session_dir, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)

            relative_path = final_path.relative_to(self.data_dir).as_posix()
            with self._connect() as connection:
                connection.execute(
                    """INSERT INTO packet_chunks
                       (chunk_id, session_id, relative_path, seq_start, seq_end,
                        sample_count, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        chunk_id,
                        session_id,
                        relative_path,
                        seq_start,
                        seq_end,
                        len(records),
                        self._utc_now(),
                    ),
                )
            indexed = True
        finally:
            temp_path.unlink(missing_ok=True)
            if linked and not indexed:
                final_path.unlink(missing_ok=True)
        return final_path

    @staticmethod
    def _required_text(value: str, field: str) -> str:
        value = value.strip()
        if not value or len(value) > 128:
            raise ValueError(f"{field} must be 1 to 128 characters")
        return value

    @staticmethod
    def _json_or_none(value: dict[str, object] | None) -> str | None:
        if value is None:
            return None
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        )

    @staticmethod
    def _utc_now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace(
            "+00:00", "Z"
        )
