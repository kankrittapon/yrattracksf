import base64
import json
import math
import re
import struct
from dataclasses import dataclass
from typing import Any

from lzstring import LZString

HEX_ID = re.compile(rb"[0-9a-f]{32}", re.IGNORECASE)


def wrap_to_180(value: float) -> float:
    wrapped = (value + 180.0) % 360.0 - 180.0
    return 180.0 if wrapped == -180.0 else wrapped


def course_to_wind(sog_knots: float, cog_degree: float, wind_from_degree: float) -> dict[str, float]:
    signed = wrap_to_180(cog_degree - wind_from_degree)
    absolute = abs(signed)
    return {
        "relative_signed_degree": signed,
        "relative_angle_degree": absolute,
        "upwind_vmg_knots": sog_knots * math.cos(math.radians(absolute)),
    }


def decode_snapshot_result(compressed: str) -> dict[str, Any]:
    value = compressed.replace(" ", "+")
    decoded = None
    decoders = (
        LZString().decompressFromEncodedURIComponent,
        LZString().decompressFromBase64,
    ) if any(item in value for item in ("-", "$")) else (
        LZString().decompressFromBase64,
        LZString().decompressFromEncodedURIComponent,
    )
    for decoder in decoders:
        try:
            decoded = decoder(value)
        except (KeyError, TypeError, ValueError):
            continue
        if decoded:
            break
    if not decoded:
        raise ValueError("Unable to decompress SailFish snapshot")
    value = json.loads(decoded)
    if not isinstance(value, dict):
        raise ValueError("Snapshot root must be an object")
    return value


def _number(runtime: list[Any], index: int) -> float | None:
    if index >= len(runtime) or runtime[index] in ("", None):
        return None
    try:
        return float(runtime[index])
    except (TypeError, ValueError):
        return None


def _integer(runtime: list[Any], index: int) -> int | None:
    value = _number(runtime, index)
    return int(value) if value is not None else None


def normalize_team(team: dict[str, Any]) -> dict[str, Any]:
    runtime = team.get("runtime") or []
    return {
        "race_cd": team.get("raceCd"),
        "team_cd": team.get("teamCd"),
        "team_name": team.get("teamName"),
        "sail_no": team.get("sailNo"),
        "device_cd": team.get("deviceCd"),
        "nationality": team.get("nationality"),
        "sog_knots": _number(runtime, 10),
        "cog_degree": _number(runtime, 16),
        "latitude": _number(runtime, 17),
        "longitude": _number(runtime, 18),
        "captured_at_ms": _integer(runtime, 22),
        "received_at_ms": _integer(runtime, 23),
        "relative_signed_degree": None,
        "relative_angle_degree": None,
        "upwind_vmg_knots": None,
        "wind_reading_captured_at_ms": None,
        # runtime[30] is VMC; runtime[27] is the race's running max SOG (the
        # SailFish track page reads them as vmc / maxSog, and our own stored
        # index-27 values never decrease within a race).
        "vmc_knots": _number(runtime, 30),
        "raw_runtime": runtime,
    }


def normalize_wind(instrument: dict[str, Any]) -> dict[str, Any]:
    runtime = instrument.get("runtime") or []
    return {
        "race_cd": instrument.get("raceCd"),
        "wind_instrument_cd": instrument.get("windInstrumentCd"),
        "wind_instrument_name": instrument.get("windInstrumentName"),
        "device_cd": instrument.get("deviceCd"),
        "roll_type": instrument.get("rollType"),
        "speed_knots": _number(runtime, 10),
        "direction_degree": _number(runtime, 16),
        "latitude": _number(runtime, 17),
        "longitude": _number(runtime, 18),
        "captured_at_ms": _integer(runtime, 22),
        "received_at_ms": _integer(runtime, 23),
        "raw_runtime": runtime,
    }


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, pos
        shift += 7


def _parse_protobuf_fields(buf: bytes) -> dict[int, Any]:
    """Minimal protobuf wire-format reader: field number -> decoded scalar/bytes.

    Only decodes what BUOY_DATA frames need (varint, fixed32 float,
    fixed64 double, length-delimited bytes) - not a general protobuf
    library, just enough to read the fields this stream actually sends.
    """
    fields: dict[int, Any] = {}
    pos = 0
    while pos < len(buf):
        tag, pos = _read_varint(buf, pos)
        field_no, wire_type = tag >> 3, tag & 0x7
        if wire_type == 0:
            fields[field_no], pos = _read_varint(buf, pos)
        elif wire_type == 1:
            fields[field_no] = struct.unpack_from("<d", buf, pos)[0]
            pos += 8
        elif wire_type == 2:
            length, pos = _read_varint(buf, pos)
            fields[field_no] = buf[pos:pos + length]
            pos += length
        elif wire_type == 5:
            fields[field_no] = struct.unpack_from("<f", buf, pos)[0]
            pos += 4
        else:
            raise ValueError(f"Unsupported protobuf wire type {wire_type}")
    return fields


def decode_buoy_frame(binary: bytes) -> dict[str, Any] | None:
    """Decode a `BUOY_DATA_<raceCd>` WebSocket binary frame into a wind reading.

    Wire format (reverse-engineered from the live feed, not a published
    schema): a 2-byte opaque prefix, then protobuf field 1 (length-delimited)
    wraps the actual record. Record field N corresponds exactly to REST
    `getRaceDatas` runtime array index (N-1) - e.g. field 11 (float) is the
    same instantaneous speed as runtime[10], field 17 (float) the same
    direction as runtime[16]. See normalize_wind() for the REST equivalent.
    """
    try:
        outer = _parse_protobuf_fields(binary[2:])
        record = _parse_protobuf_fields(outer[1])
    except (KeyError, IndexError, ValueError, struct.error):
        return None
    device_cd = record.get(4)
    if isinstance(device_cd, (bytes, bytearray)):
        device_cd = device_cd.decode("ascii", errors="replace")
    return {
        "wind_instrument_cd": device_cd,
        "speed_knots": record.get(11),
        "direction_degree": record.get(17),
        "latitude": record.get(18),
        "longitude": record.get(19),
        "captured_at_ms": record.get(23),
        "received_at_ms": record.get(24),
    }


@dataclass(slots=True)
class LiveFrame:
    kind: str
    payload: Any
    raw_text: str
    entity_ids: list[str]


def decode_live_frame(message: str) -> LiveFrame:
    if message == "\n":
        return LiveFrame("heartbeat", None, message, [])
    try:
        payload = json.loads(message)
        kind = "command" if isinstance(payload, dict) and payload.get("k") == "CMD" else "json"
        return LiveFrame(kind, payload, message, [])
    except json.JSONDecodeError:
        pass

    try:
        binary = base64.b64decode(message, validate=True)
    except Exception:
        return LiveFrame("unknown_text", message, message, [])

    entity_ids = [match.decode("ascii").lower() for match in HEX_ID.findall(binary)]
    return LiveFrame(
        "binary",
        {"size": len(binary), "base64": message},
        message,
        list(dict.fromkeys(entity_ids)),
    )
