from datetime import UTC, datetime
from email.utils import format_datetime

import pytest

from carrier_checkup.cache import SqliteCache
from carrier_checkup.resilience import (
    BreakerState,
    CircuitBreaker,
    CircuitOpenError,
    RetryPolicy,
)

# --- backoff ---------------------------------------------------------------------------


def test_backoff_grows_exponentially_and_is_capped():
    policy = RetryPolicy(base_delay=0.5, max_delay=4.0)
    full = [policy.backoff(i, rand=lambda: 1.0) for i in range(6)]
    assert full == [0.5, 1.0, 2.0, 4.0, 4.0, 4.0]


def test_backoff_uses_full_jitter():
    policy = RetryPolicy(base_delay=1.0, max_delay=8.0)
    assert policy.backoff(2, rand=lambda: 0.0) == 0.0
    assert policy.backoff(2, rand=lambda: 0.5) == 2.0


@pytest.mark.parametrize(
    ("header", "expected"),
    [("5", 5.0), ("0", 0.0), ("-3", 0.0), ("999", 30.0), ("", None), (None, None), ("soon", None)],
)
def test_retry_after_seconds(header, expected):
    assert RetryPolicy(max_retry_after=30).retry_after(header) == expected


def test_retry_after_http_date():
    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    header = format_datetime(datetime(2026, 1, 1, 12, 0, 10, tzinfo=UTC), usegmt=True)
    assert RetryPolicy().retry_after(header, now=now.timestamp()) == 10.0


# --- circuit breaker -------------------------------------------------------------------


def test_breaker_opens_after_threshold_and_half_opens_after_timeout(clock):
    breaker = CircuitBreaker(failure_threshold=2, reset_timeout=60, clock=clock)
    breaker.before_call()
    breaker.record_failure()
    assert breaker.state is BreakerState.CLOSED
    breaker.record_failure()
    assert breaker.state is BreakerState.OPEN

    with pytest.raises(CircuitOpenError) as exc:
        breaker.before_call()
    assert exc.value.retry_in == pytest.approx(60)

    clock.advance(60)
    assert breaker.state is BreakerState.HALF_OPEN
    breaker.before_call()  # one trial allowed
    with pytest.raises(CircuitOpenError):
        breaker.before_call()  # second concurrent trial refused


def test_successful_trial_closes_breaker(clock):
    breaker = CircuitBreaker(failure_threshold=1, reset_timeout=10, clock=clock)
    breaker.record_failure()
    clock.advance(10)
    breaker.before_call()
    breaker.record_success()
    assert breaker.state is BreakerState.CLOSED
    breaker.before_call()


def test_failed_trial_reopens_for_full_timeout(clock):
    breaker = CircuitBreaker(failure_threshold=1, reset_timeout=10, clock=clock)
    breaker.record_failure()
    clock.advance(10)
    breaker.before_call()
    breaker.record_failure()
    assert breaker.state is BreakerState.OPEN
    clock.advance(9)
    assert breaker.state is BreakerState.OPEN


def test_success_resets_failure_count(clock):
    breaker = CircuitBreaker(failure_threshold=2, clock=clock)
    breaker.record_failure()
    breaker.record_success()
    breaker.record_failure()
    assert breaker.state is BreakerState.CLOSED


def test_breaker_rejects_bad_threshold():
    with pytest.raises(ValueError, match="failure_threshold"):
        CircuitBreaker(failure_threshold=0)


# --- cache -----------------------------------------------------------------------------


def test_cache_roundtrip_and_age(clock):
    cache = SqliteCache(":memory:", clock=clock)
    assert cache.get("k") is None
    cache.set("k", {"a": [1, 2]})
    clock.advance(30)
    entry = cache.get("k")
    assert entry.payload == {"a": [1, 2]}
    assert entry.age(clock()) == 30
    cache.set("k", {"a": 3})
    assert cache.get("k").payload == {"a": 3}
    cache.close()


def test_cache_persists_to_disk_and_purges(tmp_path, clock):
    path = tmp_path / "nested" / "cache.sqlite3"
    cache = SqliteCache(path, clock=clock)
    cache.set("old", 1)
    clock.advance(100)
    cache.set("new", 2)
    cache.close()

    reopened = SqliteCache(path, clock=clock)
    assert reopened.get("old").payload == 1
    assert reopened.purge_older_than(50) == 1
    assert reopened.get("old") is None
    assert reopened.get("new").payload == 2
    reopened.close()


def test_cache_ignores_corrupt_rows(clock):
    cache = SqliteCache(":memory:", clock=clock)
    cache._conn.execute("INSERT INTO responses VALUES ('bad', '{not json', 0)")
    assert cache.get("bad") is None
    cache.close()
