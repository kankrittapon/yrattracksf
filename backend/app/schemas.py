from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator


class CollectorState(StrEnum):
    IDLE = "idle"
    ARMED = "armed"
    WAITING_FOR_START = "waiting_for_start"
    RECORDING = "recording"
    FINISHING = "finishing"
    COMPLETED = "completed"
    ERROR = "error"


class ArmRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class OverrideRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class RaceSyncRequest(BaseModel):
    match_cd: str = Field(min_length=16, max_length=64)


class RaceClassVisibilityRequest(BaseModel):
    public_live_enabled: bool
    public_history_enabled: bool


class MatchVisibilityRequest(BaseModel):
    is_public: bool


class MatchVisibilityScopeRequest(BaseModel):
    is_public: bool
    level_cd: str | None = Field(default=None, min_length=1, max_length=128)


class HistoryBatchRequest(BaseModel):
    race_cds: list[str] = Field(min_length=1, max_length=100)

    @field_validator("race_cds")
    @classmethod
    def validate_race_codes(cls, values: list[str]) -> list[str]:
        if any(not value or len(value) > 128 or not value.replace("-", "").replace("_", "").isalnum() for value in values):
            raise ValueError("race_cds contains an invalid identifier")
        return values


class TransportMode(StrEnum):
    WEBSOCKET = "websocket"
    SNAPSHOT_FALLBACK = "snapshot_fallback"


class CollectorStatus(BaseModel):
    race_cd: str
    state: CollectorState
    websocket_connected: bool = False
    started_at: datetime | None = None
    stopped_at: datetime | None = None
    last_message_at: datetime | None = None
    last_error: str | None = None
    messages_received: int = 0
    normalized_readings: int = 0
    reconnects: int = 0
    sailfish_status: str | None = None
    phase_source: str | None = None

    # Live token lifecycle (planned.md phase 2/4) — never populate with the
    # token value itself, only its provenance/expiry.
    token_source: str | None = None
    token_expires_at: datetime | None = None
    last_token_refresh_at: datetime | None = None

    # WebSocket transport health, kept separate from `last_error` (which is
    # reserved for fatal bootstrap failures) and from status-poll errors so
    # neither channel silently erases the other's diagnostic (planned.md #5).
    websocket_last_connected_at: datetime | None = None
    websocket_last_disconnected_at: datetime | None = None
    websocket_last_error: str | None = None
    websocket_last_error_at: datetime | None = None
    transport_mode: TransportMode = TransportMode.WEBSOCKET

    last_status_poll_error: str | None = None
    last_status_poll_error_at: datetime | None = None


class Principal(BaseModel):
    user_id: str
    email: str | None = None
    role: str
    claims: dict[str, Any] = Field(default_factory=dict)


class SetUserRoleRequest(BaseModel):
    role: str = Field(pattern="^(admin|coach|viewer)$")


class CreateSessionRequest(BaseModel):
    id_token: str = Field(min_length=10)
