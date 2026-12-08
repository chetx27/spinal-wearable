"""Deterministic, explicitly synthetic packets for tests and local demos only."""

from __future__ import annotations

import math
import random
from collections.abc import Iterator

from .packet_v2 import DeviceState, PacketV2, wrap_degrees

GENERATOR_NAME = "spinesense.synthetic.v1"

_ACTIVITIES = ("upright", "slouch", "walk", "hip_hinge", "forward_reach")
_SECONDS_PER_ACTIVITY = 20
_SAMPLE_RATE_HZ = 50
_DEGREES_PER_SECOND_PER_COUNT = 131.0
_ACCEL_COUNTS_PER_G = 16384.0
_ALERT_THRESHOLD_DEG = 15.0
_ALERT_GATE_SECONDS = 15.0


class SyntheticSessionGenerator:
    """Generate a repeatable 100-second 50 Hz protocol-shaped test session."""

    def __init__(self, seed: int = 0) -> None:
        self.seed = seed

    def packets(self) -> Iterator[PacketV2]:
        rng = random.Random(self.seed)
        total_samples = (
            len(_ACTIVITIES) * _SECONDS_PER_ACTIVITY * _SAMPLE_RATE_HZ
        )
        delta0 = 2.0
        gate_started_at: float | None = None
        cooldown_until = 0.0
        alerting = False
        previous_pitch_t: float | None = None
        previous_pitch_l: float | None = None

        for index in range(total_samples):
            elapsed_s = index / _SAMPLE_RATE_HZ
            activity_index = min(
                int(elapsed_s // _SECONDS_PER_ACTIVITY), len(_ACTIVITIES) - 1
            )
            activity = _ACTIVITIES[activity_index]
            phase_s = elapsed_s % _SECONDS_PER_ACTIVITY
            theta_t, theta_l = self._angles(activity, phase_s)
            if activity_index:
                previous_activity = _ACTIVITIES[activity_index - 1]
                previous_t, previous_l = self._angles(
                    previous_activity, float(_SECONDS_PER_ACTIVITY)
                )
                blend = min(phase_s / 2.0, 1.0)
                target_t, target_l = theta_t, theta_l
                theta_t = previous_t + (target_t - previous_t) * blend
                theta_l = previous_l + (target_l - previous_l) * blend
            theta_t += elapsed_s * 0.005
            theta_t += rng.gauss(0.0, 0.12)
            theta_l += rng.gauss(0.0, 0.12)
            delta_signed = wrap_degrees(theta_t - theta_l)
            excess = delta_signed - delta0

            if excess > _ALERT_THRESHOLD_DEG:
                if gate_started_at is None:
                    gate_started_at = elapsed_s
                gate_elapsed_ms = round((elapsed_s - gate_started_at) * 1000)
                alert = gate_elapsed_ms >= _ALERT_GATE_SECONDS * 1000
                alerting = alert
                state = DeviceState.ALERTING if alert else DeviceState.MONITORING
            else:
                if alerting:
                    cooldown_until = elapsed_s + 2.0
                alerting = False
                gate_started_at = None
                gate_elapsed_ms = 0
                state = (
                    DeviceState.COOLDOWN
                    if elapsed_s < cooldown_until
                    else DeviceState.MONITORING
                )
                alert = False

            derivative_t = self._derivative(theta_t, previous_pitch_t)
            derivative_l = self._derivative(theta_l, previous_pitch_l)
            previous_pitch_t = theta_t
            previous_pitch_l = theta_l
            yield PacketV2(
                protocol_version=2,
                seq=index & 0xFFFFFFFF,
                t_us=index * 1_000_000 // _SAMPLE_RATE_HZ,
                accel_t_x=self._accel_x(theta_t, rng),
                accel_t_y=0,
                accel_t_z=self._accel_z(theta_t, rng),
                gyro_t_x=0,
                gyro_t_y=round(derivative_t * _DEGREES_PER_SECOND_PER_COUNT),
                gyro_t_z=0,
                accel_l_x=self._accel_x(theta_l, rng),
                accel_l_y=0,
                accel_l_z=self._accel_z(theta_l, rng),
                gyro_l_x=0,
                gyro_l_y=round(derivative_l * _DEGREES_PER_SECOND_PER_COUNT),
                gyro_l_z=0,
                pitch_t=theta_t,
                pitch_l=theta_l,
                delta_signed=delta_signed,
                delta_abs=abs(delta_signed),
                delta0=delta0,
                excess=excess,
                gate_elapsed_ms=gate_elapsed_ms,
                state=state,
                alert=alert,
                battery_mv=3900,
                wifi_rssi=-52,
                i2c_err_t=0,
                i2c_err_l=0,
                loop_jitter_us=rng.randint(0, 80),
            )

    @staticmethod
    def _angles(activity: str, phase_s: float) -> tuple[float, float]:
        walk = math.sin(phase_s * 2.0 * math.pi * 1.2) * 3.0
        if activity == "slouch":
            return 38.0 + walk * 0.2, 10.0 + walk * 0.2
        if activity == "walk":
            return 10.0 + walk, 8.0 + walk
        if activity == "hip_hinge":
            return 52.0 + walk * 0.2, 39.0 + walk * 0.2
        if activity == "forward_reach":
            return 34.0 + walk * 0.2, 29.0 + walk * 0.2
        return 8.0 + walk * 0.2, 6.0 + walk * 0.2

    @staticmethod
    def _derivative(current: float, previous: float | None) -> float:
        if previous is None:
            return 0.0
        return (current - previous) * _SAMPLE_RATE_HZ

    @staticmethod
    def _accel_x(pitch_degrees: float, rng: random.Random) -> int:
        value = math.sin(math.radians(pitch_degrees)) * _ACCEL_COUNTS_PER_G
        return round(value + rng.gauss(0.0, 12.0))

    @staticmethod
    def _accel_z(pitch_degrees: float, rng: random.Random) -> int:
        value = math.cos(math.radians(pitch_degrees)) * _ACCEL_COUNTS_PER_G
        return round(value + rng.gauss(0.0, 12.0))
