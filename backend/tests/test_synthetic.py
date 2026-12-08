from spinesense.packet_v2 import DeviceState
from spinesense.synthetic import GENERATOR_NAME, SyntheticSessionGenerator


def test_generator_is_deterministic_and_marks_research_phases() -> None:
    first = list(SyntheticSessionGenerator(seed=42).packets())
    second = list(SyntheticSessionGenerator(seed=42).packets())

    assert GENERATOR_NAME == "spinesense.synthetic.v1"
    assert first == second
    assert len(first) == 5 * 20 * 50
    assert any(packet.alert for packet in first[20 * 50 : 40 * 50])
    assert not any(packet.alert for packet in first[60 * 50 : 80 * 50])
    assert all(packet.excess == packet.delta_signed - packet.delta0 for packet in first)


def test_generator_uses_15_second_gate_for_alert_state() -> None:
    packets = list(SyntheticSessionGenerator(seed=10).packets())
    slouch_samples = packets[20 * 50 : 40 * 50]
    alert_index = next(
        index for index, packet in enumerate(slouch_samples) if packet.alert
    )

    assert slouch_samples[alert_index].state is DeviceState.ALERTING
    assert slouch_samples[alert_index].gate_elapsed_ms >= 15_000
