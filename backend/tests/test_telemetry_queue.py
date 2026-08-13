import asyncio

from app.telemetry_queue import TelemetryQueue


def test_high_priority_never_drops_under_normal_load() -> None:
    queue = TelemetryQueue(high_maxsize=100, low_maxsize=10)
    for i in range(100):
        assert queue.enqueue_nowait("athlete", {"i": i}) is True
    assert queue.high_metrics.enqueued_total == 100
    assert queue.high_metrics.dropped_total == 0


def test_queue_saturation_drops_instead_of_blocking_or_growing_unbounded() -> None:
    """PHASE 2/PHASE 13.5: a full queue must not raise, block, or silently
    grow - enqueue_nowait must return False and record the drop."""
    queue = TelemetryQueue(high_maxsize=5, low_maxsize=5)
    accepted = [queue.enqueue_nowait("athlete", {"i": i}) for i in range(10)]

    assert accepted.count(True) == 5
    assert accepted.count(False) == 5
    assert queue.high_metrics.dropped_total == 5
    assert queue.high_metrics.depth == 5  # bounded, never exceeds maxsize


def test_low_priority_raw_frames_can_drop_independently_of_high_priority() -> None:
    queue = TelemetryQueue(high_maxsize=100, low_maxsize=2)
    for _ in range(2):
        assert queue.enqueue_nowait("raw", {}) is True
    assert queue.enqueue_nowait("raw", {}) is False
    assert queue.low_metrics.dropped_total == 1
    # High priority queue is entirely unaffected by low-priority pressure.
    assert queue.enqueue_nowait("athlete", {}) is True
    assert queue.high_metrics.dropped_total == 0


async def test_dequeue_drains_high_priority_before_low_priority() -> None:
    queue = TelemetryQueue(high_maxsize=10, low_maxsize=10)
    queue.enqueue_nowait("raw", {"kind": "raw"})
    queue.enqueue_nowait("athlete", {"kind": "athlete"})

    first = await queue.dequeue()
    second = await queue.dequeue()

    assert first.kind == "athlete"
    assert second.kind == "raw"


async def test_dequeue_times_out_when_empty_instead_of_hanging() -> None:
    queue = TelemetryQueue(high_maxsize=10, low_maxsize=10)

    item = await queue.dequeue(timeout=0.01)

    assert item is None


def test_oldest_item_age_reported_for_monitoring() -> None:
    queue = TelemetryQueue(high_maxsize=10, low_maxsize=10)
    assert queue.oldest_age_ms() == 0.0
    queue.enqueue_nowait("athlete", {})
    assert queue.oldest_age_ms() >= 0.0
