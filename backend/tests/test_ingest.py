from spinesense.ingest import SequenceTracker


def test_sequence_tracker_counts_gap_and_recovers_late_packet() -> None:
    tracker = SequenceTracker()

    assert tracker.observe(10) == "in_order"
    assert tracker.observe(13) == "in_order"
    assert tracker.lost_packets == 2
    assert tracker.loss_percent > 0

    assert tracker.observe(11) == "recovered"
    assert tracker.lost_packets == 1


def test_sequence_tracker_handles_wrap_and_duplicates() -> None:
    tracker = SequenceTracker()

    assert tracker.observe(0xFFFFFFFE) == "in_order"
    assert tracker.observe(0xFFFFFFFF) == "in_order"
    assert tracker.observe(0) == "in_order"
    assert tracker.observe(0) == "duplicate"
    assert tracker.lost_packets == 0


def test_old_packet_is_marked_out_of_order_without_rewinding_sequence() -> None:
    tracker = SequenceTracker()

    tracker.observe(100)
    assert tracker.observe(102) == "in_order"
    assert tracker.observe(99) == "out_of_order"
    assert tracker.highest == 102
