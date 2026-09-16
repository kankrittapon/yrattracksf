import json
from time import time

import httpx
import pytest

from app.config import Settings
from app.wind_auto import (
    WindAutoPublisher,
    format_degree_th,
    format_event,
    format_source,
    pick_primary_race,
)


def _settings(**overrides) -> Settings:
    base = {
        "wind_auto_enabled": True,
        "wind_auto_exec_url": "https://script.google.com/macros/s/TEST/exec",
        "wind_auto_ingest_token": "secret-token",
        "wind_auto_poll_seconds": 10.0,
        "wind_auto_post_interval_seconds": 30.0,
        "wind_auto_speed_smooth_seconds": 0.001,
    }
    base.update(overrides)
    return Settings(**base)


def _wind(*, speed=12.5, degree=183.0, captured_ms=None, wind_instrument_cd="w1") -> dict:
    now_ms = int(time() * 1000)
    return {
        "wind_instrument_cd": wind_instrument_cd,
        "speed_knots": speed,
        "direction_degree": degree,
        "captured_at_ms": captured_ms if captured_ms is not None else now_ms,
        "received_at_ms": now_ms,
    }


class FakeSailfish:
    async def discover_races(self):
        return [{"matchCd": "m1", "matchName": "ACDC International"}]

    async def sync_races(self, match_cd: str):
        return [
            {"raceCd": "race1", "matchCd": "m1", "raceName": "ILCA4", "rounds": "13", "status": "50"},
            {"raceCd": "race2", "matchCd": "m1", "raceName": "ILCA6", "rounds": "13", "status": "10"},
        ]


class CapturedPost:
    def __init__(self, response_body: dict) -> None:
        self.requests: list[httpx.Request] = []
        self.response_body = response_body

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200, json=self.response_body)


def _publisher(response_body=None, **settings_overrides) -> tuple:
    captured = CapturedPost(response_body or {"ok": True, "sheetRow": 7})
    publisher = WindAutoPublisher(_settings(**settings_overrides), FakeSailfish())
    publisher._http = httpx.AsyncClient(transport=httpx.MockTransport(captured.handler))
    publisher._matches = {
        "m1": {
            "match_name": "ACDC International",
            "primary_race_cd": "race1",
            "race": {"raceCd": "race1", "raceName": "Fleet A", "rounds": "13", "status": "50"},
        }
    }
    return publisher, captured


def test_format_degree_th_matches_extension() -> None:
    assert format_degree_th(0) == "เหนือ (N) (0°)"
    assert format_degree_th(45) == "ตะวันออกเฉียงเหนือ (NE) (45°)"
    assert format_degree_th(183) == "ใต้ (S) (183°)"
    assert format_degree_th(360) == "เหนือ (N) (360°)"


def test_format_event_strips_commas() -> None:
    assert format_event("ACDC, International", "Fleet A", "13") == "ACDC  International Fleet A R13"


def test_format_source() -> None:
    assert format_source("Fleet A", "13") == "Fleet A R13"
    assert format_source(None, None) == "SailFish"


def test_pick_primary_race_prefers_live() -> None:
    waiting = {"raceCd": "r1", "status": "10"}
    live = {"raceCd": "r2", "status": "50"}
    assert pick_primary_race([waiting, live]) == live
    assert pick_primary_race([waiting]) == waiting
    assert pick_primary_race([]) is None


async def test_process_reading_posts_fresh_buoy_reading() -> None:
    publisher, captured = _publisher()
    await publisher._process_wind_reading("m1", _wind())

    assert len(captured.requests) == 1
    request = captured.requests[0]
    # Token travels in the POST JSON body only - never in the URL.
    assert "secret-token" not in str(request.url)
    body = json.loads(request.content.decode())
    assert body["token"] == "secret-token"
    assert body["source"] == "Fleet A R13"
    assert body["degree_text"] == "ใต้ (S) (183°)"
    assert body["degree_num"] == 183.0
    assert body["speed_kts"] == 12.5
    assert body["event"] == "ACDC International Fleet A R13"
    assert publisher.stats.posts_ok == 1
    assert publisher.stats.last_post_ok_at is not None
    assert publisher._states["m1"].active is True


async def test_process_skips_duplicate_captured_frame() -> None:
    publisher, captured = _publisher()
    wind = _wind()
    await publisher._process_wind_reading("m1", wind)
    await publisher._process_wind_reading("m1", wind)
    assert len(captured.requests) == 1


async def test_stale_reading_never_posts() -> None:
    now_ms = int(time() * 1000)
    publisher, captured = _publisher()
    await publisher._process_wind_reading("m1", _wind(captured_ms=now_ms - 3_600_000))

    assert captured.requests == []
    assert publisher._states["m1"].active is False


async def test_unknown_match_is_ignored() -> None:
    publisher, captured = _publisher()
    await publisher._process_wind_reading("not-a-match", _wind())
    assert captured.requests == []


async def test_second_instrument_on_same_topic_is_ignored() -> None:
    publisher, captured = _publisher()
    await publisher._process_wind_reading("m1", _wind(wind_instrument_cd="w1", degree=183.0))
    await publisher._process_wind_reading(
        "m1", _wind(wind_instrument_cd="w2", degree=45.0, captured_ms=int(time() * 1000) + 1)
    )
    assert len(captured.requests) == 1
    body = json.loads(captured.requests[0].content.decode())
    assert body["degree_num"] == 183.0


async def test_rejected_response_counts_and_returns_false() -> None:
    publisher, captured = _publisher(response_body={"ok": False, "reason": "locked, try again"})
    await publisher._process_wind_reading("m1", _wind())

    assert publisher.stats.posts_ok == 0
    assert publisher.stats.posts_rejected == 1


async def test_http_200_with_unexpected_body_is_not_trusted() -> None:
    # Apps Script always answers HTTP 200 - only {"ok": true} counts.
    publisher, captured = _publisher(response_body={"unexpected": "shape"})
    await publisher._process_wind_reading("m1", _wind())

    assert publisher.stats.posts_ok == 0
    assert publisher.stats.posts_rejected == 1


async def test_missing_exec_url_skips_quietly() -> None:
    publisher, captured = _publisher(wind_auto_exec_url="")
    await publisher._process_wind_reading("m1", _wind())

    assert captured.requests == []
    assert publisher.stats.posts_ok == 0


async def test_disabled_publisher_does_not_start() -> None:
    publisher = WindAutoPublisher(_settings(wind_auto_enabled=False), FakeSailfish())
    await publisher.start()
    assert publisher._task is None
    await publisher.shutdown()


async def test_discover_picks_one_primary_race_per_match() -> None:
    publisher, _ = _publisher()
    await publisher._discover()

    assert set(publisher._matches) == {"m1"}
    # race1 is live (status 50), race2 is only waiting - primary must be race1.
    assert publisher._matches["m1"]["primary_race_cd"] == "race1"
    assert publisher._matches["m1"]["match_name"] == "ACDC International"
    assert publisher.stats.discoveries == 1


async def test_discover_excludes_finished_and_hawkcast_races() -> None:
    publisher, _ = _publisher()
    publisher._matches = {}  # empty results legitimately keep nothing, not "discovery failed"

    class SailfishWithFinished(FakeSailfish):
        async def sync_races(self, match_cd: str):
            return [
                {"raceCd": "dead", "status": "99"},
                {"raceCd": "hawkcast:abc", "status": "50"},
            ]

    publisher.sailfish = SailfishWithFinished()
    await publisher._discover()
    assert publisher._matches == {}


async def test_discover_failure_keeps_previous_matches() -> None:
    publisher, _ = _publisher()

    class BrokenSailfish(FakeSailfish):
        async def discover_races(self):
            raise RuntimeError("sailfish down")

    previous = dict(publisher._matches)
    publisher.sailfish = BrokenSailfish()
    await publisher._discover()
    assert publisher._matches == previous


async def test_current_readings_updates_every_frame_not_just_on_post() -> None:
    # The sheet-posting path throttles (only on a meaningful change or
    # every wind_auto_post_interval_seconds) - current_readings() must NOT
    # inherit that throttle, since it's meant to back a realtime endpoint.
    publisher, captured = _publisher(wind_auto_post_interval_seconds=999.0)
    now_ms = int(time() * 1000)

    await publisher._process_wind_reading("m1", _wind(degree=100.0, speed=5.0, captured_ms=now_ms))
    assert len(captured.requests) == 1  # first frame always posts (state.last_degree was None)

    # A tiny change that wouldn't clear the post threshold, and posting is
    # throttled to 999s - but current_readings() should reflect it anyway.
    await publisher._process_wind_reading(
        "m1", _wind(degree=100.3, speed=5.02, captured_ms=now_ms + 1000)
    )
    assert len(captured.requests) == 1  # still not posted again

    readings = publisher.current_readings()
    assert len(readings) == 1
    assert readings[0]["match_cd"] == "m1"
    assert readings[0]["degree"] == pytest.approx(100.3)
    assert readings[0]["source"] == "Fleet A R13"
    assert "age_seconds" in readings[0]


async def test_current_readings_excludes_inactive_matches() -> None:
    publisher, _ = _publisher()
    assert publisher.current_readings() == []
