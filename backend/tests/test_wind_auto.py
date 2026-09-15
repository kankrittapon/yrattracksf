import json
from time import time

import httpx
import pytest

from app.config import Settings
from app.wind_auto import (
    WindAutoPublisher,
    format_degree_th,
    format_event,
    normalize_boat_class,
    pick_main_instrument,
)


def _settings(**overrides) -> Settings:
    base = {
        "wind_auto_enabled": True,
        "wind_auto_exec_url": "https://script.google.com/macros/s/TEST/exec",
        "wind_auto_ingest_token": "secret-token",
        "wind_auto_poll_seconds": 10.0,
        "wind_auto_post_interval_seconds": 30.0,
    }
    base.update(overrides)
    return Settings(**base)


def _runtime(*, speed=12.5, degree=183.0, captured_ms=None) -> list:
    now_ms = int(time() * 1000)
    runtime = [""] * 24
    runtime[10] = speed
    runtime[16] = degree
    runtime[22] = captured_ms if captured_ms is not None else now_ms
    runtime[23] = now_ms
    return runtime


def _snapshot(**overrides) -> dict:
    now_ms = int(time() * 1000)
    snapshot = {
        "matchCd": "m1",
        "matchName": "ACDC International",
        "levelCd": "l1",
        "levelName": "ILCA4",
        "raceName": "Fleet A",
        "rounds": "13",
        "windInstrumentList": [
            {
                "raceCd": "race1",
                "windInstrumentCd": "w1",
                "windInstrumentName": "Main Buoy",
                "deviceCd": "d1",
                "rollType": "main",
                "runtime": _runtime(),
            }
        ],
    }
    snapshot.update(overrides)
    snapshot["_now_ms"] = now_ms
    return snapshot


class FakeSailfish:
    def __init__(self, snapshot: dict | None = None) -> None:
        self.snapshot = snapshot or _snapshot()

    async def discover_races(self):
        return [{"matchCd": "m1", "matchName": "ACDC International"}]

    async def sync_races(self, match_cd: str):
        return [{
            "raceCd": "race1",
            "matchCd": "m1",
            "matchName": "ACDC International",
            "levelCd": "l1",
            "raceName": "ILCA4",
            "status": "50",
        }]

    async def get_snapshot(self, race_cd: str, at_ms: int):
        assert race_cd == "race1"
        return self.snapshot


class CapturedPost:
    def __init__(self, response_body: dict) -> None:
        self.requests: list[httpx.Request] = []
        self.response_body = response_body

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200, json=self.response_body)


def _publisher(snapshot=None, response_body=None, **settings_overrides) -> tuple:
    captured = CapturedPost(response_body or {"ok": True, "sheetRow": 7})
    publisher = WindAutoPublisher(_settings(**settings_overrides), FakeSailfish(snapshot))
    publisher._http = httpx.AsyncClient(transport=httpx.MockTransport(captured.handler))
    publisher._candidates = {"race1": {"raceCd": "race1", "status": "50"}}
    return publisher, captured


def test_format_degree_th_matches_extension() -> None:
    assert format_degree_th(0) == "เหนือ (N) (0°)"
    assert format_degree_th(45) == "ตะวันออกเฉียงเหนือ (NE) (45°)"
    assert format_degree_th(183) == "ใต้ (S) (183°)"
    assert format_degree_th(360) == "เหนือ (N) (360°)"


def test_normalize_boat_class_aliases() -> None:
    assert normalize_boat_class("ILCA4") == "ILCA4"
    assert normalize_boat_class("ILCA 4") == "ILCA4"
    assert normalize_boat_class("OPTIMIST NEW") == "Optimist"
    assert normalize_boat_class("something-else") == "อื่นๆ"
    assert normalize_boat_class(None, "") == "อื่นๆ"
    # First candidate wins.
    assert normalize_boat_class("ILCA6", "ILCA4") == "ILCA6"


def test_format_event_strips_commas() -> None:
    assert format_event("ACDC, International", "Fleet A", "13") == "ACDC  International Fleet A R13"


def test_pick_main_instrument_prefers_main() -> None:
    aux = {"windInstrumentCd": "aux", "rollType": "aux"}
    main = {"windInstrumentCd": "main", "rollType": "main"}
    assert pick_main_instrument([aux, main]) == main
    assert pick_main_instrument([aux]) == aux
    assert pick_main_instrument([]) is None


async def test_poll_posts_fresh_buoy_reading() -> None:
    publisher, captured = _publisher()
    await publisher._poll_race("race1")

    assert len(captured.requests) == 1
    request = captured.requests[0]
    # Token travels in the POST JSON body only - never in the URL.
    assert "secret-token" not in str(request.url)
    body = json.loads(request.content.decode())
    assert body["token"] == "secret-token"
    assert body["boat_class"] == "ILCA4"
    assert body["degree_text"] == "ใต้ (S) (183°)"
    assert body["degree_num"] == 183.0
    assert body["speed_kts"] == 12.5
    assert body["event"] == "ACDC International Fleet A R13"
    assert publisher.stats.posts_ok == 1
    assert publisher.stats.last_post_ok_at is not None
    assert publisher._states["race1"].active is True


async def test_poll_skips_duplicate_captured_frame() -> None:
    publisher, captured = _publisher()
    await publisher._poll_race("race1")
    await publisher._poll_race("race1")
    assert len(captured.requests) == 1


async def test_stale_buoy_never_posts() -> None:
    now_ms = int(time() * 1000)
    snapshot = _snapshot()
    instrument = snapshot["windInstrumentList"][0]
    instrument["runtime"] = _runtime(captured_ms=now_ms - 3_600_000)
    publisher, captured = _publisher(snapshot)
    await publisher._poll_race("race1")

    assert captured.requests == []
    assert publisher._states["race1"].active is False


async def test_rejected_response_counts_and_returns_false() -> None:
    publisher, captured = _publisher(response_body={"ok": False, "reason": "bad boat_class"})
    await publisher._poll_race("race1")

    assert publisher.stats.posts_ok == 0
    assert publisher.stats.posts_rejected == 1


async def test_http_200_with_unexpected_body_is_not_trusted() -> None:
    # Apps Script always answers HTTP 200 - only {"ok": true} counts.
    publisher, captured = _publisher(response_body={"unexpected": "shape"})
    await publisher._poll_race("race1")

    assert publisher.stats.posts_ok == 0
    assert publisher.stats.posts_rejected == 1


async def test_missing_exec_url_skips_quietly() -> None:
    publisher, captured = _publisher(wind_auto_exec_url="")
    await publisher._poll_race("race1")

    assert captured.requests == []
    assert publisher.stats.posts_ok == 0


async def test_disabled_publisher_does_not_start() -> None:
    publisher = WindAutoPublisher(_settings(wind_auto_enabled=False), FakeSailfish())
    await publisher.start()
    assert publisher._task is None
    await publisher.shutdown()


async def test_discover_collects_open_races_only() -> None:
    publisher, _ = _publisher()

    class SailfishWithFinished(FakeSailfish):
        async def sync_races(self, match_cd: str):
            return [
                {"raceCd": "race1", "status": "50"},
                {"raceCd": "dead", "status": "99"},
                {"raceCd": "hawkcast:abc", "status": "50"},
            ]

    publisher.sailfish = SailfishWithFinished()
    await publisher._discover()
    assert set(publisher._candidates) == {"race1"}
    assert publisher.stats.discoveries == 1


async def test_discover_failure_keeps_previous_candidates() -> None:
    publisher, _ = _publisher()

    class BrokenSailfish(FakeSailfish):
        async def discover_races(self):
            raise RuntimeError("sailfish down")

    publisher._candidates = {"race1": {"raceCd": "race1"}}
    publisher.sailfish = BrokenSailfish()
    await publisher._discover()
    assert set(publisher._candidates) == {"race1"}
