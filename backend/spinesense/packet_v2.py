"""Versioned CSV packet codec for SpineSense device telemetry."""

from __future__ import annotations

import csv
import io
import math
import zlib
from dataclasses import dataclass
from enum import StrEnum


class PacketValidationError(ValueError):
    """Raised when a packet is malformed or fails integrity checks."""


class DeviceState(StrEnum):
    BOOT = "BOOT"
    IDLE = "IDLE"
    CALIBRATING = "CALIBRATING"
    MONITORING = "MONITORING"
    ALERTING = "ALERTING"
    COOLDOWN = "COOLDOWN"
    SENSOR_FAULT = "SENSOR_FAULT"


WIRE_FIELDS = (
    "protocol_version",
    "seq",
    "t_us",
    "accel_t_x",
    "accel_t_y",
    "accel_t_z",
    "gyro_t_x",
    "gyro_t_y",
    "gyro_t_z",
    "accel_l_x",
    "accel_l_y",
    "accel_l_z",
    "gyro_l_x",
    "gyro_l_y",
    "gyro_l_z",
    "pitch_t",
    "pitch_l",
    "delta_signed",
    "delta_abs",
    "delta0",
    "excess",
    "gate_elapsed_ms",
    "state",
    "alert",
    "battery_mv",
    "wifi_rssi",
    "i2c_err_t",
    "i2c_err_l",
    "loop_jitter_us",
)

_INTEGER_FIELDS = {
    "protocol_version",
    "seq",
    "t_us",
    "accel_t_x",
    "accel_t_y",
    "accel_t_z",
    "gyro_t_x",
    "gyro_t_y",
    "gyro_t_z",
    "accel_l_x",
    "accel_l_y",
    "accel_l_z",
    "gyro_l_x",
    "gyro_l_y",
    "gyro_l_z",
    "gate_elapsed_ms",
    "alert",
    "battery_mv",
    "wifi_rssi",
    "i2c_err_t",
    "i2c_err_l",
    "loop_jitter_us",
}


@dataclass(frozen=True, slots=True)
class PacketV2:
    protocol_version: int
    seq: int
    t_us: int
    accel_t_x: int
    accel_t_y: int
    accel_t_z: int
    gyro_t_x: int
    gyro_t_y: int
    gyro_t_z: int
    accel_l_x: int
    accel_l_y: int
    accel_l_z: int
    gyro_l_x: int
    gyro_l_y: int
    gyro_l_z: int
    pitch_t: float
    pitch_l: float
    delta_signed: float
    delta_abs: float
    delta0: float
    excess: float
    gate_elapsed_ms: int
    state: DeviceState
    alert: bool
    battery_mv: int
    wifi_rssi: int
    i2c_err_t: int
    i2c_err_l: int
    loop_jitter_us: int

    def wire_values(self) -> tuple[object, ...]:
        return tuple(
            int(self.alert) if name == "alert" else getattr(self, name)
            for name in WIRE_FIELDS
        )


def _validate_packet(packet: PacketV2) -> None:
    if packet.protocol_version != 2:
        raise PacketValidationError("unsupported protocol version")
    if not 0 <= packet.seq <= 0xFFFFFFFF:
        raise PacketValidationError("seq must be an unsigned 32-bit integer")
    if not 0 <= packet.t_us <= 0xFFFFFFFFFFFFFFFF:
        raise PacketValidationError("t_us must be an unsigned 64-bit integer")
    if not isinstance(packet.state, DeviceState):
        raise PacketValidationError("state must be a known device state")
    if not isinstance(packet.alert, bool):
        raise PacketValidationError("alert must be a boolean")

    for name in (
        "pitch_t",
        "pitch_l",
        "delta_signed",
        "delta_abs",
        "delta0",
        "excess",
    ):
        if not math.isfinite(getattr(packet, name)):
            raise PacketValidationError(f"{name} must be finite")
    for name in (
        "gate_elapsed_ms",
        "battery_mv",
        "i2c_err_t",
        "i2c_err_l",
        "loop_jitter_us",
    ):
        if getattr(packet, name) < 0:
            raise PacketValidationError(f"{name} must be non-negative")
    for name in ("pitch_t", "pitch_l", "delta_signed", "delta0"):
        if not -180.0 <= getattr(packet, name) <= 180.0:
            raise PacketValidationError(f"{name} must be in [-180, 180]")
    if not 0.0 <= packet.delta_abs <= 180.0:
        raise PacketValidationError("delta_abs must be in [0, 180]")
    if not math.isclose(
        packet.delta_abs, abs(packet.delta_signed), abs_tol=0.02
    ):
        raise PacketValidationError("delta_abs does not match delta_signed")
    if not math.isclose(
        packet.excess, packet.delta_signed - packet.delta0, abs_tol=0.02
    ):
        raise PacketValidationError("excess does not match delta_signed - delta0")


def wrap_degrees(angle: float) -> float:
    """Wrap an angle to [-180, 180)."""
    if not math.isfinite(angle):
        raise ValueError("angle must be finite")
    return (angle + 180.0) % 360.0 - 180.0


def encode_packet(packet: PacketV2) -> bytes:
    _validate_packet(packet)

    text = io.StringIO(newline="")
    csv.writer(text, lineterminator="").writerow(packet.wire_values())
    payload = text.getvalue().encode("ascii")
    checksum = zlib.crc32(payload) & 0xFFFFFFFF
    return payload + f",{checksum:08x}\n".encode("ascii")


def decode_packet(datagram: bytes) -> PacketV2:
    try:
        line = datagram.rstrip(b"\r\n")
        payload, checksum_text = line.rsplit(b",", 1)
        supplied_checksum = int(checksum_text, 16)
        payload_text = payload.decode("ascii")
        values = next(csv.reader([payload_text], strict=True))
    except (UnicodeDecodeError, ValueError, csv.Error, StopIteration) as error:
        raise PacketValidationError("packet is not valid v2 CSV") from error

    expected_checksum = zlib.crc32(payload) & 0xFFFFFFFF
    if supplied_checksum != expected_checksum:
        raise PacketValidationError("CRC mismatch")
    if len(values) != len(WIRE_FIELDS):
        raise PacketValidationError(
            f"expected {len(WIRE_FIELDS)} fields, received {len(values)}"
        )

    parsed: dict[str, object] = {}
    for name, value in zip(WIRE_FIELDS, values, strict=True):
        if name == "state":
            try:
                parsed[name] = DeviceState(value)
            except ValueError as error:
                raise PacketValidationError(f"unknown device state: {value}") from error
        elif name == "alert":
            if value not in {"0", "1"}:
                raise PacketValidationError("alert must be 0 or 1")
            parsed[name] = value == "1"
        elif name in _INTEGER_FIELDS:
            try:
                parsed[name] = int(value)
            except ValueError as error:
                raise PacketValidationError(f"{name} must be an integer") from error
        else:
            try:
                number = float(value)
            except ValueError as error:
                raise PacketValidationError(f"{name} must be numeric") from error
            if not math.isfinite(number):
                raise PacketValidationError(f"{name} must be finite")
            parsed[name] = number

    packet = PacketV2(**parsed)
    _validate_packet(packet)
    return packet
