import time

import pyarrow.parquet as pq

import spinesense.ingest as ingest_module
from spinesense.ingest import UdpIngestProtocol
from spinesense.packet_v2 import DeviceState, PacketV2, encode_packet
from spinesense.store import ReceivedPacket, Store

PROVENANCE = {
    "firmware_version": "test-fw",
    "firmware_git_hash": "0123456789abcdef",
    "filter_parameters": {"filter_type": "complementary", "alpha": 0.98},
    "calibration": {"delta0_deg": 0.0},
    "placement": {"t4_l3_distance_cm": 25.0},
    "analysis_version": "test-analysis",
}


def packet(seq: int, t_us: int) -> PacketV2:
    return PacketV2(
        protocol_version=2,
        seq=seq,
        t_us=t_us,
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


def seed_live_context(store: Store, session_id: str, sample: PacketV2) -> None:
    received_at_ns = time.time_ns()
    store.write_packet_chunk(
        session_id,
        [
            ReceivedPacket(
                sample,
                received_at_ns,
                received_at_ns - sample.t_us * 1000,
                raw_datagram=encode_packet(sample),
                sample_age_ms=0.0,
                live=True,
            )
        ],
    )


def test_udp_ingest_persists_unique_packets_and_does_not_replay_late_values(
    tmp_path,
) -> None:
    store = Store(tmp_path)
    consent_id = store.create_consent("subject-01", "protocol-1")
    session_id = store.create_session(
        "subject-01", "protocol-1", consent_id, "real", **PROVENANCE
    )
    seed_live_context(store, session_id, packet(99, 1_980_000))
    updates: list[dict[str, object]] = []
    ingestor = UdpIngestProtocol(store, lambda: session_id, updates.append)
    ingestor.begin_session(session_id)

    ingestor.datagram_received(encode_packet(packet(100, 2_000_000)), ("127.0.0.1", 1))
    time.sleep(0.05)
    ingestor.datagram_received(encode_packet(packet(102, 2_040_000)), ("127.0.0.1", 1))
    ingestor.datagram_received(encode_packet(packet(101, 2_020_000)), ("127.0.0.1", 1))
    ingestor.flush()

    assert [update["packet"]["seq"] for update in updates] == [100, 102]
    assert ingestor.health()["state"] == "MONITORING"
    assert ingestor.sequence.lost_packets == 0
    with store._connect() as connection:
        chunks = connection.execute(
            "SELECT relative_path, sample_count "
            "FROM packet_chunks WHERE session_id = ?",
            (session_id,),
        ).fetchall()
    assert sum(chunk["sample_count"] for chunk in chunks) == 4
    stored = [
        row
        for chunk in chunks
        for row in pq.read_table(tmp_path / chunk["relative_path"]).to_pylist()
    ]
    assert {row["seq"] for row in stored} == {99, 100, 101, 102}


def test_corrupt_udp_packet_is_not_persisted(tmp_path) -> None:
    store = Store(tmp_path)
    consent_id = store.create_consent("subject-01", "protocol-1")
    session_id = store.create_session(
        "subject-01", "protocol-1", consent_id, "real", **PROVENANCE
    )
    ingestor = UdpIngestProtocol(store, lambda: session_id, lambda _update: None)
    ingestor.datagram_received(b"2,0,broken,00000000\n", ("127.0.0.1", 1))

    assert ingestor.protocol_errors == 1
    assert ingestor.pending == []
    with store._connect() as connection:
        issue = connection.execute(
            "SELECT category FROM ingest_issues"
        ).fetchone()
    assert issue["category"] == "invalid_packet"


def test_stale_backfill_is_stored_but_not_published_as_live(tmp_path) -> None:
    store = Store(tmp_path)
    consent_id = store.create_consent("subject-01", "protocol-1")
    session_id = store.create_session(
        "subject-01", "protocol-1", consent_id, "real", **PROVENANCE
    )
    seed_live_context(store, session_id, packet(1, 1_000_000))

    updates: list[dict[str, object]] = []
    ingestor = UdpIngestProtocol(store, lambda: session_id, updates.append)
    ingestor.begin_session(session_id)
    time.sleep(0.35)
    ingestor.datagram_received(
        encode_packet(packet(2, 1_020_000)), ("127.0.0.1", 1)
    )

    assert updates == []
    assert ingestor.backfill_packets == 1
    assert ingestor.health()["stale"] is True
    assert len(ingestor.pending) == 1


def test_initial_burst_is_held_back_until_stream_is_proven_live(tmp_path) -> None:
    store = Store(tmp_path)
    consent_id = store.create_consent("subject-01", "protocol-1")
    session_id = store.create_session(
        "subject-01", "protocol-1", consent_id, "real", **PROVENANCE
    )
    updates: list[dict[str, object]] = []
    ingestor = UdpIngestProtocol(store, lambda: session_id, updates.append)
    ingestor.begin_session(session_id)

    for seq in range(20):
        ingestor.datagram_received(
            encode_packet(packet(seq, 1_000_000 + seq * 20_000)),
            ("127.0.0.1", 1),
        )

    assert updates == []
    assert ingestor.freshness_mode == "backfill"
    assert ingestor.backfill_packets > 0
    assert ingestor.health()["state"] == "STALE"


def test_steady_initial_stream_releases_only_latest_sample_after_warmup(
    tmp_path, monkeypatch
) -> None:
    store = Store(tmp_path)
    consent_id = store.create_consent("subject-01", "protocol-1")
    session_id = store.create_session(
        "subject-01", "protocol-1", consent_id, "real", **PROVENANCE
    )
    updates: list[dict[str, object]] = []
    ingestor = UdpIngestProtocol(store, lambda: session_id, updates.append)
    ingestor.begin_session(session_id)
    clock = {"ns": 10_000_000_000}
    monkeypatch.setattr(ingest_module.time, "time_ns", lambda: clock["ns"])
    monkeypatch.setattr(ingest_module.time, "monotonic_ns", lambda: clock["ns"])

    for seq in range(16):
        ingestor.datagram_received(
            encode_packet(packet(seq, 1_000_000 + seq * 20_000)),
            ("127.0.0.1", 1),
        )
        clock["ns"] += 20_000_000

    assert ingestor.freshness_mode == "live"
    assert [update["packet"]["seq"] for update in updates] == [15]
    assert ingestor.health()["stale"] is False
