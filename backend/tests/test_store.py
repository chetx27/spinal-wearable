import os
import sqlite3
import stat

import pyarrow.parquet as pq
import pytest

from spinesense.packet_v2 import DeviceState, PacketV2
from spinesense.store import ReceivedPacket, Store, new_ulid
from spinesense.synthetic import GENERATOR_NAME

PROVENANCE = {
    "firmware_version": "test-fw",
    "firmware_git_hash": "0123456789abcdef",
    "filter_parameters": {"filter_type": "complementary", "alpha": 0.98},
    "calibration": {"delta0_deg": 0.0},
    "placement": {"t4_l3_distance_cm": 25.0},
    "analysis_version": "test-analysis",
}


def packet() -> PacketV2:
    return PacketV2(
        protocol_version=2,
        seq=7,
        t_us=250_000,
        accel_t_x=0,
        accel_t_y=0,
        accel_t_z=16384,
        gyro_t_x=0,
        gyro_t_y=0,
        gyro_t_z=0,
        accel_l_x=0,
        accel_l_y=0,
        accel_l_z=16384,
        gyro_l_x=0,
        gyro_l_y=0,
        gyro_l_z=0,
        pitch_t=0.0,
        pitch_l=0.0,
        delta_signed=0.0,
        delta_abs=0.0,
        delta0=0.0,
        excess=0.0,
        gate_elapsed_ms=0,
        state=DeviceState.MONITORING,
        alert=False,
        battery_mv=4000,
        wifi_rssi=-45,
        i2c_err_t=0,
        i2c_err_l=0,
        loop_jitter_us=10,
    )


def test_real_session_requires_matching_active_consent(tmp_path) -> None:
    store = Store(tmp_path)
    with pytest.raises(ValueError, match="require a recorded consent"):
        store.create_session("subject-01", "protocol-1", None, "real")

    consent_id = store.create_consent("subject-01", "protocol-1")
    session_id = store.create_session(
        "subject-01", "protocol-1", consent_id, "real", **PROVENANCE
    )
    session = store.get_session(session_id)

    assert session is not None
    assert session["status"] == "active"
    assert session["data_origin"] == "real"
    assert len(session_id) == 26
    assert session["calibration"] == {"delta0_deg": 0.0}


def test_consent_cannot_be_reused_for_another_subject_or_protocol(tmp_path) -> None:
    store = Store(tmp_path)
    consent_id = store.create_consent("subject-01", "protocol-1")

    with pytest.raises(ValueError, match="match subject and protocol"):
        store.create_session(
            "subject-02", "protocol-1", consent_id, "real", **PROVENANCE
        )
    with pytest.raises(ValueError, match="match subject and protocol"):
        store.create_session(
            "subject-01", "protocol-2", consent_id, "real", **PROVENANCE
        )


def test_real_session_requires_reproducibility_provenance(tmp_path) -> None:
    store = Store(tmp_path)
    consent_id = store.create_consent("subject-01", "protocol-1")

    with pytest.raises(ValueError, match="require firmware, filter"):
        store.create_session(
            "subject-01", "protocol-1", consent_id, "real"
        )


def test_synthetic_session_requires_and_records_named_generator(tmp_path) -> None:
    store = Store(tmp_path)
    with pytest.raises(ValueError, match="must name the generator"):
        store.create_session("demo-subject", "demo-v1", None, "synthetic")

    session_id = store.create_session(
        "demo-subject",
        "demo-v1",
        None,
        "synthetic",
        synthetic_generator=GENERATOR_NAME,
    )

    assert store.get_session(session_id)["synthetic_generator"] == GENERATOR_NAME


def test_chunk_is_written_as_immutable_parquet_and_indexed(tmp_path) -> None:
    store = Store(tmp_path)
    consent_id = store.create_consent("subject-01", "protocol-1")
    session_id = store.create_session(
        "subject-01", "protocol-1", consent_id, "real", **PROVENANCE
    )

    chunk_path = store.write_packet_chunk(
        session_id,
        [
            ReceivedPacket(
                packet(),
                received_at_ns=1234,
                clock_offset_ns=500,
                raw_datagram=b"valid packet bytes",
            )
        ],
    )

    assert chunk_path is not None
    table = pq.read_table(chunk_path)
    row = table.to_pylist()[0]
    assert row["seq"] == 7
    assert row["state"] == "MONITORING"
    assert row["received_at_ns"] == 1234
    assert row["clock_offset_ns"] == 500
    assert row["raw_datagram"] == b"valid packet bytes"
    assert store.latest_packet_context(session_id) == {
        "seq": 7,
        "t_us": 250_000,
        "received_at_ns": 1234,
        "clock_offset_ns": 500,
    }
    with store._connect() as connection:
        chunks = connection.execute(
            "SELECT relative_path, sample_count "
            "FROM packet_chunks WHERE session_id = ?",
            (session_id,),
        ).fetchall()
    assert len(chunks) == 1
    assert chunks[0]["sample_count"] == 1
    assert (tmp_path / chunks[0]["relative_path"]).exists()


def test_new_ulid_is_26_character_crockford_string() -> None:
    identifier = new_ulid()

    assert len(identifier) == 26
    assert all(char in "0123456789ABCDEFGHJKMNPQRSTVWXYZ" for char in identifier)


def test_store_migrates_existing_session_table(tmp_path) -> None:
    database_path = tmp_path / "spinesense.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """CREATE TABLE sessions (
                session_id TEXT PRIMARY KEY,
                subject_id TEXT NOT NULL,
                consent_id TEXT,
                protocol_version TEXT NOT NULL,
                data_origin TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                stopped_at TEXT
            )"""
        )

    store = Store(tmp_path)

    with store._connect() as connection:
        columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(sessions)")
        }
        migration = connection.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE version IN (1, 2)"
        ).fetchone()
    assert {
        "synthetic_generator",
        "firmware_version",
        "firmware_git_hash",
        "filter_parameters_json",
        "calibration_json",
        "placement_json",
        "analysis_version",
    }.issubset(columns)
    assert migration[0] == 2


def test_store_refuses_world_accessible_data_directory_without_chmod(tmp_path) -> None:
    data_dir = tmp_path / "shared"
    data_dir.mkdir(mode=0o755)
    data_dir.chmod(0o755)

    with pytest.raises(PermissionError, match="must be private"):
        Store(data_dir)

    assert stat.S_IMODE(os.stat(data_dir).st_mode) == 0o755
