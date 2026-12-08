"""UDP packet validation, ordering, buffering, and health accounting."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from dataclasses import asdict
from typing import Callable, cast

from .packet_v2 import PacketValidationError, decode_packet
from .store import ReceivedPacket, Store

_UINT32_MASK = 0xFFFFFFFF
_HALF_UINT32 = 0x80000000
_MAX_TRACKED_GAP = 10_000
_TRACE_INTERVAL_NS = 40_000_000


class SequenceTracker:
    def __init__(self) -> None:
        self.highest: int | None = None
        self.missing: set[int] = set()
        self.recent: deque[int] = deque(maxlen=4096)
        self.recent_set: set[int] = set()
        self.unique_packets = 0
        self.lost_packets = 0
        self.duplicates = 0
        self.out_of_order = 0

    def observe(self, seq: int) -> str:
        if seq in self.recent_set:
            self.duplicates += 1
            return "duplicate"

        if self.highest is None:
            self.highest = seq
            result = "in_order"
        else:
            distance = (seq - self.highest) & _UINT32_MASK
            if distance == 0:
                self.duplicates += 1
                return "duplicate"
            if distance < _HALF_UINT32:
                if distance > 1:
                    gap = distance - 1
                    self.lost_packets += gap
                    if gap <= _MAX_TRACKED_GAP:
                        self.missing.update(
                            (self.highest + offset) & _UINT32_MASK
                            for offset in range(1, distance)
                        )
                self.highest = seq
                result = "in_order"
            else:
                self.out_of_order += 1
                if seq in self.missing:
                    self.missing.remove(seq)
                    self.lost_packets = max(0, self.lost_packets - 1)
                    result = "recovered"
                else:
                    result = "out_of_order"

        if len(self.recent) == self.recent.maxlen:
            expired = self.recent[0]
            self.recent_set.discard(expired)
        self.recent.append(seq)
        self.recent_set.add(seq)
        self.unique_packets += 1
        return result

    @property
    def loss_percent(self) -> float:
        denominator = self.unique_packets + self.lost_packets
        if denominator == 0:
            return 0.0
        return 100.0 * self.lost_packets / denominator


class UdpIngestProtocol(asyncio.DatagramProtocol):
    def __init__(
        self,
        store: Store,
        get_active_session: Callable[[], str | None],
        publish: Callable[[dict[str, object]], None],
    ) -> None:
        self.store = store
        self.get_active_session = get_active_session
        self.publish = publish
        self.transport: asyncio.DatagramTransport | None = None
        self.active_session: str | None = None
        self.sequence = SequenceTracker()
        self.pending: list[ReceivedPacket] = []
        self.pending_session: str | None = None
        self.data_origin: str | None = None
        self.last_packet: ReceivedPacket | None = None
        self.last_sample_age_ms: float | None = None
        self.last_arrival_monotonic_ns: int | None = None
        self.last_trace_published_ns: int | None = None
        self.arrival_times_ns: deque[int] = deque(maxlen=250)
        self.clock_offset_ns: int | None = None
        self.protocol_errors = 0
        self.backfill_packets = 0
        self.freshness_mode = "unknown"
        self.warmup_first_device_t_us: int | None = None
        self.warmup_first_received_ns: int | None = None
        self.warmup_count = 0

    def begin_session(self, session_id: str) -> None:
        if self.pending:
            self.flush()
        session = self.store.get_session(session_id)
        if session is None:
            raise ValueError(f"session not found: {session_id}")
        self.active_session = session_id
        self.data_origin = str(session["data_origin"])
        self.sequence = SequenceTracker()
        self.last_packet = None
        self.last_sample_age_ms = None
        self.last_arrival_monotonic_ns = None
        self.last_trace_published_ns = None
        self.arrival_times_ns.clear()
        self.clock_offset_ns = None
        self.backfill_packets = 0
        self.freshness_mode = "unknown"
        self.warmup_first_device_t_us = None
        self.warmup_first_received_ns = None
        self.warmup_count = 0
        previous = self.store.latest_packet_context(session_id)
        if previous is not None:
            self.sequence.highest = previous["seq"]
            self.clock_offset_ns = previous["clock_offset_ns"]
            self.freshness_mode = "known"

    def end_session(self) -> None:
        if self.pending:
            self.flush()
        self.active_session = None
        self.data_origin = None
        self.sequence = SequenceTracker()
        self.last_packet = None
        self.last_sample_age_ms = None
        self.last_arrival_monotonic_ns = None
        self.last_trace_published_ns = None
        self.arrival_times_ns.clear()
        self.clock_offset_ns = None
        self.backfill_packets = 0
        self.freshness_mode = "unknown"
        self.warmup_first_device_t_us = None
        self.warmup_first_received_ns = None
        self.warmup_count = 0

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = cast(asyncio.DatagramTransport, transport)

    def datagram_received(self, data: bytes, _addr: tuple[str, int]) -> None:
        try:
            packet = decode_packet(data)
        except PacketValidationError as error:
            self.protocol_errors += 1
            self.store.record_issue(
                self.get_active_session(), "invalid_packet", str(error)
            )
            return

        session_id = self.get_active_session()
        if session_id is None:
            self.store.record_issue(None, "no_active_session", "valid packet ignored")
            return
        if session_id != self.active_session:
            self.begin_session(session_id)

        ordering = self.sequence.observe(packet.seq)
        if ordering == "duplicate":
            self.store.record_issue(session_id, "duplicate_packet", f"seq={packet.seq}")
            return
        if ordering == "out_of_order":
            self.store.record_issue(
                session_id, "out_of_order_packet", f"seq={packet.seq}"
            )

        received_at_ns = time.time_ns()
        offset = received_at_ns - packet.t_us * 1000
        if self.clock_offset_ns is None:
            self.clock_offset_ns = offset
            sample_age_ms = 0.0
        else:
            sample_age_ms = (
                received_at_ns
                - (packet.t_us * 1000 + self.clock_offset_ns)
            ) / 1_000_000
        is_fresh = abs(sample_age_ms) <= 300
        live = False
        if ordering == "in_order":
            if self.freshness_mode == "unknown":
                if self.warmup_first_device_t_us is None:
                    self.warmup_first_device_t_us = packet.t_us
                    self.warmup_first_received_ns = received_at_ns
                self.warmup_count += 1
                device_span_ms = (
                    packet.t_us - self.warmup_first_device_t_us
                ) / 1000
                arrival_span_ms = (
                    received_at_ns - self.warmup_first_received_ns
                ) / 1_000_000
                if not is_fresh or device_span_ms - arrival_span_ms > 300:
                    self.freshness_mode = "backfill"
                    self.backfill_packets += self.warmup_count
                    self.warmup_count = 0
                elif arrival_span_ms >= 300:
                    self.freshness_mode = "live"
                    live = True
                    self.warmup_count = 0
            elif self.freshness_mode in {"known", "live", "backfill"}:
                if is_fresh:
                    self.freshness_mode = "live"
                    live = True
                else:
                    self.freshness_mode = "backfill"
                    self.backfill_packets += 1
        if live:
            self.clock_offset_ns = round(
                0.95 * self.clock_offset_ns + 0.05 * offset
            )
        received = ReceivedPacket(
            packet=packet,
            received_at_ns=received_at_ns,
            clock_offset_ns=self.clock_offset_ns,
            raw_datagram=data,
            ordering=ordering,
            sample_age_ms=sample_age_ms,
            live=live,
        )
        if self.pending_session not in {None, session_id}:
            self.flush()
        self.pending_session = session_id
        self.pending.append(received)
        if live:
            self.last_packet = received
            self.last_sample_age_ms = sample_age_ms
            arrival_monotonic_ns = time.monotonic_ns()
            self.last_arrival_monotonic_ns = arrival_monotonic_ns
            self.arrival_times_ns.append(self.last_arrival_monotonic_ns)
            if (
                self.last_trace_published_ns is None
                or arrival_monotonic_ns - self.last_trace_published_ns
                >= _TRACE_INTERVAL_NS
            ):
                self.publish(
                    {
                        "channel": "trace",
                        "session_id": session_id,
                        "data_origin": self.data_origin,
                        "packet": {
                            **asdict(packet),
                            "state": packet.state.value,
                        },
                        "received_at_ns": received_at_ns,
                        "clock_offset_ns": self.clock_offset_ns,
                        "sample_age_ms": sample_age_ms,
                        "ordering": ordering,
                    }
                )
                self.last_trace_published_ns = arrival_monotonic_ns

    def error_received(self, error: Exception) -> None:
        self.store.record_issue(
            self.get_active_session(), "udp_error", f"{type(error).__name__}: {error}"
        )

    def flush(self) -> None:
        if not self.pending:
            return
        session_id = self.pending_session
        if session_id is None:
            return
        self.store.write_packet_chunk(session_id, self.pending)
        self.pending = []
        self.pending_session = None

    def health(self, stale_after_ms: int = 300) -> dict[str, object]:
        now = time.monotonic_ns()
        active_session_id = self.get_active_session()
        age_ms = (
            None
            if self.last_arrival_monotonic_ns is None
            else (now - self.last_arrival_monotonic_ns) / 1_000_000
        )
        packet = self.last_packet.packet if self.last_packet else None
        if len(self.arrival_times_ns) >= 2:
            elapsed_s = (
                self.arrival_times_ns[-1] - self.arrival_times_ns[0]
            ) / 1_000_000_000
            sample_rate_hz = (
                (len(self.arrival_times_ns) - 1) / elapsed_s
                if elapsed_s > 0
                else None
            )
        else:
            sample_rate_hz = None
        stale = active_session_id is None or age_ms is None or age_ms > stale_after_ms
        return {
            "channel": "health",
            "active_session_id": active_session_id,
            "data_origin": self.data_origin,
            "state": "STALE" if stale or packet is None else packet.state.value,
            "stale": stale,
            "last_packet_age_ms": age_ms,
            "last_device_sample_age_ms": self.last_sample_age_ms,
            "sample_rate_hz": sample_rate_hz,
            "packet_loss_percent": self.sequence.loss_percent,
            "seq_gaps": self.sequence.lost_packets,
            "duplicates": self.sequence.duplicates,
            "out_of_order": self.sequence.out_of_order,
            "clock_offset_ms": (
                None
                if self.clock_offset_ns is None
                else self.clock_offset_ns / 1_000_000
            ),
            "battery_mv": packet.battery_mv if packet else None,
            "wifi_rssi_dbm": packet.wifi_rssi if packet else None,
            "loop_jitter_us": packet.loop_jitter_us if packet else None,
            "protocol_errors": self.protocol_errors,
            "backfill_packets": self.backfill_packets,
            "freshness_mode": self.freshness_mode,
        }
