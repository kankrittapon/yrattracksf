from functools import lru_cache
from typing import Annotated, Any

from pydantic import Field, HttpUrl, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "SailFish Collector"
    environment: str = "development"
    log_level: str = "INFO"
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )

    supabase_url: str = ""
    supabase_service_role_key: str = ""
    supabase_jwt_secret: str = ""

    sailfish_base_url: str = "https://www.saill.cn"
    sailfish_tenant_id: str = "139"
    sailfish_username: str = ""
    sailfish_password: str = ""
    sailfish_live_token: str = ""
    sailfish_live_token_refresh_seconds: int = 60
    sailfish_snapshot_fallback_enabled: bool = True
    sailfish_snapshot_fallback_seconds: float = 1.0

    token_encryption_key: str = ""
    snapshot_interval_seconds: int = 10
    race_status_poll_seconds: float = 2.0
    history_import_delay_minutes: int = 20
    history_import_retry_minutes: int = 15
    history_scheduler_interval_seconds: int = 30
    tracker_poll_seconds: float = 5.0
    tracker_online_seconds: int = 15
    tracker_stale_seconds: int = 60

    # HawkCast exposes no explicit waiting/live/finished state anywhere in
    # its payload (confirmed by inspecting real captured production data
    # across every message type: gps, ranking, event_snapshot,
    # heat_discovered, connection, event_poll - none carry a lifecycle
    # field; `ranking[].status` and `ranking[].is_goal` are always empty/
    # false in real data). Packet silence is the only observable signal,
    # so a race is marked finished (sailfish_status="99") once no ingest
    # has touched it for this long - a documented, deliberate fallback,
    # not a guess.
    hawkcast_finish_timeout_seconds: float = 300.0
    hawkcast_lifecycle_poll_seconds: float = 60.0
    raw_retention_days: int = 30
    wind_freshness_seconds: int = 5
    batch_flush_seconds: float = 1.0
    batch_size: int = 500

    archive_database_url: str = ""
    raw_runtime_clear_after_hours: int = 24
    archive_after_days: int = 7
    archive_scheduler_interval_seconds: int = 3600

    # Local-PostgreSQL-first telemetry pipeline. local_database_url defaults
    # to archive_database_url (same instance, ai-brain:5433) since that is
    # the only local Postgres this project provisions; kept separate so the
    # two can diverge later without renaming anything.
    local_database_url: str = ""
    telemetry_queue_maxsize: int = 20_000
    telemetry_low_priority_queue_maxsize: int = 5_000
    telemetry_batch_size: int = 200
    telemetry_flush_interval_ms: int = 150
    live_sync_interval_ms: int = 350
    local_telemetry_retention_days: int = 30
    local_raw_retention_days: int = 14
    supabase_raw_messages_enabled: bool = False
    supabase_retry_min_seconds: float = 1.0
    supabase_retry_max_seconds: float = 60.0

    # Firebase: Auth (identity) + Realtime Database (live state only - never
    # full telemetry history, see app/firebase_live.py). Admin SDK looks for
    # GOOGLE_APPLICATION_CREDENTIALS itself if firebase_credentials_path is
    # unset, so both the explicit path and the standard env var work.
    firebase_project_id: str = ""
    firebase_database_url: str = ""
    firebase_credentials_path: str = ""
    firebase_live_sync_interval_ms: int = 350
    firebase_retry_min_seconds: float = 1.0
    firebase_retry_max_seconds: float = 60.0

    # Supabase critical-dependency removal: races/teams/matches/devices/
    # collector-control-state/history-import jobs now live in Local
    # PostgreSQL (app/local_metadata.py). Supabase is LEGACY/OPTIONAL from
    # here on - ArchiveManager (the one remaining component that still
    # polls Supabase directly, to migrate pre-refactor cold telemetry out
    # of it) is disabled by default so a down/removed Supabase project
    # never produces retry spam in normal operation.
    supabase_legacy_archive_enabled: bool = False
    local_bootstrap_retry_min_seconds: float = 1.0
    local_bootstrap_retry_max_seconds: float = 30.0

    # Wind-auto publisher (wind-frontend system): polls SailFish snapshots
    # directly for wind-buoy instruments and POSTs readings to the Google
    # Apps Script doPost() endpoint. Fully independent from the collector/
    # arm pipeline - no DB, Firebase, or Supabase involvement. Disabled by
    # default; enable only after the Apps Script side is deployed and the
    # exec URL + ingest token below are set.
    wind_auto_enabled: bool = False
    wind_auto_discovery_seconds: float = 300.0
    wind_auto_poll_seconds: float = 10.0
    wind_auto_fresh_seconds: int = 60
    wind_auto_stale_seconds: int = 120
    wind_auto_post_interval_seconds: float = 30.0
    wind_auto_speed_smooth_seconds: float = 15.0
    wind_auto_exec_url: str = ""
    wind_auto_ingest_token: str = ""
    wind_auto_timeout_seconds: float = 10.0

    # Auto-arm monitor (old-system refactor): discovers open SailFish races
    # and arms exactly those with live status (50). Replaces manual
    # POST /collectors/{race}/arm and the removed auto-arm-on-sync side
    # effect. Disabled by default; dry-run mode only logs what it WOULD
    # arm so one full race day can be observed before enabling for real.
    auto_arm_enabled: bool = False
    auto_arm_dry_run: bool = True
    auto_arm_discovery_seconds: float = 120.0
    auto_arm_max_armed: int = 10
    auto_arm_stagger_seconds: float = 0.5

    @field_validator("local_database_url", mode="after")
    @classmethod
    def default_local_database_url(cls, value: str, info: Any) -> str:
        if value:
            return value
        return info.data.get("archive_database_url", "")

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
