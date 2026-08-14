export type Section = "overview" | "live" | "history" | "compare" | "control" | "quality" | "settings";

export interface Race {
  race_cd: string;
  match_cd: string;
  level_cd: string | null;
  name: string | null;
  rounds: string | null;
  group_name: string | null;
  sailfish_status: string | null;
  main_wind_instrument_cd: string | null;
  start_at: string | null;
  end_at: string | null;
  history_imported_at: string | null;
  archived_at: string | null;
  collection_enabled: boolean;
  updated_at: string;
  match?: {name: string} | null;
  race_class?: {
    name: string;
    public_live_enabled?: boolean;
    public_history_enabled?: boolean;
  } | null;
}

export interface Match {
  match_cd: string;
  name: string;
  starts_at: string | null;
  ends_at: string | null;
  is_public: boolean;
  synced_at: string;
}

export interface RaceClass {
  level_cd: string;
  match_cd: string;
  name: string;
  public_live_enabled: boolean;
  public_history_enabled: boolean;
}

export interface HistoryImport {
  race_cd: string;
  status: "pending" | "running" | "completed" | "error";
  scheduled_for: string;
  progress_percent: number;
  athlete_readings_count: number;
  wind_readings_count: number;
  last_error: string | null;
}

export interface Team {
  race_cd: string;
  team_cd: string;
  team_name: string | null;
  sail_no: string | null;
  nationality: string | null;
  device_cd: string | null;
}

export interface AthleteState {
  race_cd: string;
  team_cd: string;
  captured_at_ms: number;
  sog_knots: number | null;
  cog_degree: number | null;
  latitude: number | null;
  longitude: number | null;
  relative_signed_degree: number | null;
  relative_angle_degree: number | null;
  upwind_vmg_knots: number | null;
  vmc_knots: number | null;
  // Only ever populated for source="hawkcast" live readings (HawkCast
  // publishes a rank field the client provides; SailFish has no
  // equivalent live-rank concept) - stays null for SailFish, never
  // fabricated.
  rank: number | null;
  updated_at: string;
}

export interface WindState {
  race_cd: string;
  wind_instrument_cd: string;
  captured_at_ms: number;
  speed_knots: number | null;
  direction_degree: number | null;
  latitude: number | null;
  longitude: number | null;
  updated_at: string;
}

// Shape published by backend/app/firebase_live.py to
// /live/{raceId}/athletes/{teamId} and /live/{raceId}/wind/{instrumentId}.
// Deliberately smaller than AthleteState/WindState - Firebase RTDB carries
// live-render fields only (position/speed/heading/rank), not the richer
// computed fields (relative wind angle, VMG) that stay local-Postgres-only;
// mapFirebaseAthlete/mapFirebaseWind below fill those with null.
export interface FirebaseLiveAthlete {
  lat: number | null;
  lon: number | null;
  speed: number | null;
  heading: number | null;
  rank: number | null;
  deviceId: string | null;
  source: string;
  capturedAtMs: number;
  updatedAt: number;
}

export interface FirebaseLiveWind {
  speed: number | null;
  heading: number | null;
  lat: number | null;
  lon: number | null;
  capturedAtMs: number;
  updatedAt: number;
}

export function mapFirebaseAthlete(raceCd: string, teamCd: string, node: FirebaseLiveAthlete): AthleteState {
  return {
    race_cd: raceCd,
    team_cd: teamCd,
    captured_at_ms: node.capturedAtMs,
    sog_knots: node.speed,
    cog_degree: node.heading,
    latitude: node.lat,
    longitude: node.lon,
    relative_signed_degree: null,
    relative_angle_degree: null,
    upwind_vmg_knots: null,
    vmc_knots: null,
    rank: node.rank,
    updated_at: new Date(node.updatedAt || Date.now()).toISOString(),
  };
}

export function mapFirebaseWind(raceCd: string, instrumentCd: string, node: FirebaseLiveWind): WindState {
  return {
    race_cd: raceCd,
    wind_instrument_cd: instrumentCd,
    captured_at_ms: node.capturedAtMs,
    speed_knots: node.speed,
    direction_degree: node.heading,
    latitude: node.lat,
    longitude: node.lon,
    updated_at: new Date(node.updatedAt || Date.now()).toISOString(),
  };
}

export interface Collector {
  race_cd: string;
  state: string;
  websocket_connected: boolean;
  sailfish_status: string | null;
  last_message_at: string | null;
  last_error: string | null;
  messages_received: number;
  reconnects: number;
  token_source: "automatic" | "environment" | "unavailable" | null;
  token_expires_at: string | null;
  websocket_last_error: string | null;
  websocket_last_error_at: string | null;
  transport_mode: "websocket" | "snapshot_fallback";
  last_status_poll_error: string | null;
}
