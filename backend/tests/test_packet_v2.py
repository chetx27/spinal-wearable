from dataclasses import replace

import pytest

from spinesense.packet_v2 import (
    DeviceState,
    PacketV2,
    PacketValidationError,
    decode_packet,
    encode_packet,
    wrap_degrees,
)


def sample_packet() -> PacketV2:
    return PacketV2(
        protocol_version=2,
        seq=0xFFFFFFFF,
        t_us=123456789,
        accel_t_x=0,
        accel_t_y=8192,
        accel_t_z=14189,
        gyro_t_x=1,
        gyro_t_y=-2,
        gyro_t_z=3,
        accel_l_x=0,
        accel_l_y=0,
        accel_l_z=16384,
        gyro_l_x=0,
        gyro_l_y=0,
        gyro_l_z=0,
        pitch_t=30.25,
        pitch_l=10.0,
        delta_signed=20.25,
        delta_abs=20.25,
        delta0=2.0,
        excess=18.25,
        gate_elapsed_ms=15000,
        state=DeviceState.ALERTING,
        alert=True,
        battery_mv=3900,
        wifi_rssi=-55,
        i2c_err_t=0,
        i2c_err_l=1,
        loop_jitter_us=120,
    )


def test_packet_round_trips_with_crc_and_unsigned_sequence() -> None:
    packet = sample_packet()

    assert decode_packet(encode_packet(packet)) == packet


def test_packet_rejects_corruption_and_unsupported_version() -> None:
    encoded = encode_packet(sample_packet())
    corrupted = encoded.replace(b"30.25", b"31.25")
    assert corrupted != encoded
    with pytest.raises(PacketValidationError, match="CRC mismatch"):
        decode_packet(corrupted)

    version_two = encode_packet(sample_packet())
    wrong_version_payload = version_two.replace(b"2,4294967295", b"3,4294967295")
    payload, _checksum = wrong_version_payload.rstrip().rsplit(b",", 1)
    import zlib

    rechecksummed = payload + f",{zlib.crc32(payload) & 0xFFFFFFFF:08x}\n".encode()
    with pytest.raises(PacketValidationError, match="unsupported protocol version"):
        decode_packet(rechecksummed)


def test_packet_encoder_rejects_inconsistent_derived_fields() -> None:
    invalid = replace(sample_packet(), excess=17.0)
    with pytest.raises(PacketValidationError, match="excess does not match"):
        encode_packet(invalid)


@pytest.mark.parametrize(
    ("angle", "expected"),
    [(0, 0), (180, -180), (-180, -180), (540, -180), (-540, -180), (181, -179)],
)
def test_wrap_degrees(angle: float, expected: float) -> None:
    assert wrap_degrees(angle) == expected


def test_wrap_degrees_rejects_non_finite_values() -> None:
    with pytest.raises(ValueError, match="finite"):
        wrap_degrees(float("nan"))


def test_wrap_degrees_range_and_periodicity_properties() -> None:
    for angle in range(-10_000, 10_001, 7):
        wrapped = wrap_degrees(float(angle))
        assert -180.0 <= wrapped < 180.0
        assert wrap_degrees(float(angle + 360)) == wrapped
