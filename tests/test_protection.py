"""Unit tests of the rate limiter and of how the client is identified behind proxies."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from carta_clara.web.protection import (
    DAILY_LIMIT_ENV,
    PROXY_HOPS_ENV,
    DailyLimiter,
    RateLimiter,
    client_key,
    daily_limit,
    too_many_requests,
    trusted_proxy_hops,
)


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _scope(host: str, *forwarded: str) -> dict[str, object]:
    headers = [(b"x-forwarded-for", value.encode()) for value in forwarded]
    return {"type": "http", "client": (host, 1234), "headers": headers}


def test_limit_is_a_sliding_window() -> None:
    clock = _Clock()
    limiter = RateLimiter(limit=2, window=60, clock=clock)

    assert limiter.hit("a") is None
    clock.now += 40
    assert limiter.hit("a") is None
    assert limiter.hit("a") == 20
    clock.now += 20  # The first request leaves the window; the second is still in it.
    assert limiter.hit("a") is None
    assert limiter.hit("a") == 40


def test_rejected_requests_do_not_extend_the_wait() -> None:
    clock = _Clock()
    limiter = RateLimiter(limit=1, window=60, clock=clock)
    limiter.hit("a")

    for _ in range(5):
        clock.now += 10
        assert limiter.hit("a") is not None
    clock.now += 10
    assert limiter.hit("a") is None


def test_keys_are_independent_and_forgotten() -> None:
    clock = _Clock()
    limiter = RateLimiter(limit=1, window=60, clock=clock)

    assert limiter.hit("a") is None
    assert limiter.hit("b") is None
    assert limiter.tracked_keys() == 2
    clock.now += 120
    assert limiter.hit("c") is None
    assert limiter.tracked_keys() == 1


@pytest.mark.parametrize(
    ("hops", "host", "forwarded", "expected"),
    [
        # Without trusted proxies the header is ignored: anyone can send it.
        (0, "203.0.113.5", ["198.51.100.1"], "203.0.113.5"),
        # The proxy appends the real address; entries further left are made up by the client.
        (1, "10.0.0.1", ["1.1.1.1, 203.0.113.5"], "203.0.113.5"),
        (1, "10.0.0.1", ["1.1.1.1", "203.0.113.5"], "203.0.113.5"),
        (2, "10.0.0.1", ["1.1.1.1, 203.0.113.5, 10.0.0.2"], "203.0.113.5"),
        (1, "10.0.0.1", ["203.0.113.5:4711"], "203.0.113.5"),
        # Missing, short or invalid header: the connection address.
        (1, "10.0.0.1", [], "10.0.0.1"),
        (2, "10.0.0.1", ["203.0.113.5"], "10.0.0.1"),
        (1, "10.0.0.1", ["whatever"], "10.0.0.1"),
        # One IPv6 user has a whole /64.
        (0, "2001:db8:1:2:aaaa::1", [], "2001:db8:1:2::/64"),
        (1, "10.0.0.1", ["[2001:db8:1:2:bbbb::2]:4711"], "2001:db8:1:2::/64"),
        (0, "::ffff:203.0.113.5", [], "203.0.113.5"),
    ],
)
def test_client_key(hops: int, host: str, forwarded: list[str], expected: str) -> None:
    assert client_key(_scope(host, *forwarded), hops) == expected


def test_proxy_hops_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PROXY_HOPS_ENV, raising=False)
    assert trusted_proxy_hops() == 0
    monkeypatch.setenv(PROXY_HOPS_ENV, "2")
    assert trusted_proxy_hops() == 2
    for invalid in ("-1", "si"):
        monkeypatch.setenv(PROXY_HOPS_ENV, invalid)
        with pytest.raises(ValueError):
            trusted_proxy_hops()


@pytest.mark.parametrize(("seconds", "wait"), [(5, "1 minuto."), (61, "2 minutos.")])
def test_wait_is_shown_in_minutes(seconds: int, wait: str) -> None:
    notice = too_many_requests(seconds)

    assert notice.message.endswith(wait)
    assert notice.headers == {"Retry-After": str(seconds)}


# --- Daily limit ----------------------------------------------------------------------------


def test_daily_limit_resets_the_next_day() -> None:
    now = [datetime(2026, 12, 6, 23, 59, 0, tzinfo=UTC)]
    limiter = DailyLimiter(2, now=lambda: now[0])

    assert [limiter.take() for _ in range(3)] == [True, True, False]
    assert limiter.seconds_to_reset() == 60
    now[0] += timedelta(minutes=1)
    assert [limiter.take() for _ in range(3)] == [True, True, False]


def test_simultaneous_letters_cannot_exceed_the_daily_limit() -> None:
    limiter = DailyLimiter(20)

    with ThreadPoolExecutor(max_workers=16) as pool:
        taken = list(pool.map(lambda _: limiter.take(), range(200)))

    assert sum(taken) == 20


def test_daily_limit_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(DAILY_LIMIT_ENV, raising=False)
    assert daily_limit() == 100
    for value in ("0", "250"):
        monkeypatch.setenv(DAILY_LIMIT_ENV, value)
        assert daily_limit() == int(value)
    monkeypatch.setenv(DAILY_LIMIT_ENV, "-1")
    with pytest.raises(ValueError):
        daily_limit()
