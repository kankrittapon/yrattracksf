import base64
import json

import pytest
from lzstring import LZString

from app.decoder import (
    course_to_wind,
    decode_buoy_frame,
    decode_live_frame,
    decode_snapshot_result,
    normalize_team,
    wrap_to_180,
)


def test_wrap_to_180() -> None:
    assert wrap_to_180(190) == -170
    assert wrap_to_180(-190) == 170
    assert wrap_to_180(360) == 0


def test_course_to_wind() -> None:
    result = course_to_wind(4, 45, 0)
    assert result["relative_signed_degree"] == 45
    assert result["relative_angle_degree"] == 45
    assert round(result["upwind_vmg_knots"], 5) == 2.82843


def test_normalize_team_uses_team_identity() -> None:
    runtime = [""] * 51
    runtime[10] = "2.5"
    runtime[16] = "270"
    runtime[17] = "12.6"
    runtime[18] = "100.9"
    runtime[22] = "1784963889000"
    runtime[23] = "1784963884400"
    result = normalize_team({
        "raceCd": "race",
        "teamCd": "team-a",
        "deviceCd": "shared-device",
        "runtime": runtime,
    })
    assert result["team_cd"] == "team-a"
    assert result["sog_knots"] == 2.5
    assert result["captured_at_ms"] == 1784963889000
    assert result["relative_signed_degree"] is None
    assert result["relative_angle_degree"] is None
    assert result["upwind_vmg_knots"] is None
    assert result["wind_reading_captured_at_ms"] is None
    assert result["vmc_knots"] is None


def test_normalize_team_reads_vmc_from_runtime_index_30() -> None:
    # SailFish's track page maps runtime[30] -> vmc and runtime[27] -> maxSog.
    runtime = [""] * 51
    runtime[27] = "6.1"   # running max SOG - must not leak into vmc_knots
    runtime[30] = "-1.25"  # VMC can be negative when sailing away from the mark
    result = normalize_team({"raceCd": "race", "teamCd": "team-a", "runtime": runtime})
    assert result["vmc_knots"] == -1.25


def test_live_frame_types() -> None:
    assert decode_live_frame("\n").kind == "heartbeat"
    command = decode_live_frame(json.dumps({"k": "CMD", "v": "CONNECTED"}))
    assert command.kind == "command"
    sample = "ciIgOGZlMDllNDY1NzdjNGIxODhlNDg5NmFjN2U1NTk1NDZdEAaePY0BAABAQJEBl/+QfvtSKUCZAQK4WbxYOllAqAEKuAGYwY7B+jPAAaCkjsH6Mw=="
    binary = decode_live_frame(sample)
    assert binary.kind == "binary"
    assert "8fe09e46577c4b188e4896ac7e559546" in binary.entity_ids


def test_decode_buoy_frame_matches_rest_field_layout() -> None:
    # Captured live from a race's BUOY_DATA_<raceCd> WebSocket topic and
    # cross-checked against the REST getRaceDatas runtime array for the
    # same instrument at the same moment (see wind_auto.py module docstring
    # for why the WS feed is used instead of REST polling).
    sample = (
        "cmwKWSIgNmE4NDlhYjY0N2IwNGUzMDkyNDMzZjQ5NzM0YzhhZDNdZTQqQI0BINqRQpEBhbG"
        "FIAdnQUCZAUWduYeEKGFAqAEyuAGYgOq/ijTAAdzH6b+KNKICAi0y"
    )
    binary = base64.b64decode(sample)
    wind = decode_buoy_frame(binary)
    assert wind is not None
    assert wind["wind_instrument_cd"] == "6a849ab647b04e3092433f49734c8ad3"
    assert wind["speed_knots"] == pytest.approx(2.6594479084014893)
    assert wind["direction_degree"] == pytest.approx(72.926025390625)
    assert wind["latitude"] == pytest.approx(34.804905)
    assert wind["longitude"] == pytest.approx(137.266178)
    assert wind["captured_at_ms"] == 1789524607000
    assert wind["received_at_ms"] == 1789524599772


def test_decode_buoy_frame_rejects_non_wind_binary_frame() -> None:
    # A SAIL_DATA (boat) binary frame has a different field layout - must
    # not silently return plausible-looking garbage.
    sample = "ciIgOGZlMDllNDY1NzdjNGIxODhlNDg5NmFjN2U1NTk1NDZdEAaePY0BAABAQJEBl/+QfvtSKUCZAQK4WbxYOllAqAEKuAGYwY7B+jPAAaCkjsH6Mw=="
    binary = base64.b64decode(sample)
    assert decode_buoy_frame(binary) is None


def test_replay_uri_safe_payload() -> None:
    payload = {"team-1": [["", "value"]], "kind": "replay"}
    compressed = LZString().compressToEncodedURIComponent(json.dumps(payload))
    assert decode_snapshot_result(compressed) == payload
