"use client";

import {useCallback, useEffect, useMemo, useState} from "react";
import {onValue, ref} from "firebase/database";
import {Activity, Anchor, Clock3, Compass, Gauge, Play, Radio, RotateCcw, Satellite, Square, Wind} from "lucide-react";
import {getFirebaseDatabase} from "@/lib/firebase";
import {bangkokTime, directionName, freshness, mapErrorMessage, number} from "@/lib/format";
import {useVisibleInterval} from "@/lib/use-visible-interval";
import type {FirebaseLiveAthlete, FirebaseLiveWind} from "@/types/dashboard";

// Public catalog/race metadata come from the backend (Local PostgreSQL) -
// the legacy Supabase RPCs (get_public_race_catalog/get_public_race/
// get_public_race_wind/get_public_wind_history) are gone; Supabase is no
// longer reachable in production and this page must work regardless.
// Live telemetry is read directly from Firebase RTDB (/live/{raceCd}),
// gated by the publicRaces/{raceId} rule (see firebase/database.rules.json
// and app/public.py) instead of a blanket anonymous-read rule. Finished
// races still use the already-Local-PostgreSQL-backed
// /public/archive/athlete-history endpoint.

interface CatalogRace {
  match_cd: string;
  match_name: string;
  level_cd: string;
  class_name: string;
  race_cd: string;
  race_name: string | null;
  rounds: string | null;
  sailfish_status: string;
  public_mode: "live" | "history";
  start_at: string | null;
  end_at: string | null;
  archived_at: string | null;
}

interface PublicAthlete {
  team_cd: string;
  team_name: string | null;
  sail_no: string | null;
  nationality: string | null;
  captured_at_ms: number | null;
  sog_knots: number | null;
  cog_degree: number | null;
  wind_speed_knots?: number | null;
  wind_direction_degree?: number | null;
  relative_signed_degree: number | null;
  relative_angle_degree: number | null;
  upwind_vmg_knots: number | null;
  vmc_knots?: number | null;
  updated_at?: string | null;
}

interface PublicRaceMeta {
  race: {
    race_cd: string;
    match_name: string;
    class_name: string;
    race_name: string | null;
    rounds: string | null;
    status: string;
    start_at: string | null;
    end_at: string | null;
    archived_at: string | null;
  };
  tracker_status: {track_open: boolean} | null;
  athletes: Array<{team_cd: string; team_name: string | null; sail_no: string | null; nationality: string | null}>;
}

interface CurrentWind {
  speed_knots: number | null;
  direction_degree: number | null;
  captured_at_ms: number | null;
  updated_at: string | null;
}

function apiBase(): string | null {
  const api = process.env.NEXT_PUBLIC_CONTROL_API_URL;
  return api ? api.replace(/\/$/, "") : null;
}

async function publicGet<T>(path: string): Promise<T> {
  const api = apiBase();
  if (!api) throw new Error("ยังไม่ได้ตั้งค่าที่อยู่ระบบควบคุม");
  const response = await fetch(`${api}${path}`);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return (await response.json()) as T;
}

export default function PublicTelemetryPage() {
  const [catalog, setCatalog] = useState<CatalogRace[]>([]);
  const [mode, setMode] = useState<"live" | "history">("live");
  const [matchCd, setMatchCd] = useState("");
  const [levelCd, setLevelCd] = useState("");
  const [raceCd, setRaceCd] = useState("");
  const [meta, setMeta] = useState<PublicRaceMeta | null>(null);
  const [teamCd, setTeamCd] = useState("");
  const [history, setHistory] = useState<PublicAthlete[]>([]);
  const [message, setMessage] = useState("กำลังโหลดรายการที่อนุญาตให้บุคคลทั่วไปดู…");
  const [lastReceivedAt, setLastReceivedAt] = useState<number | null>(null);
  const [liveAthletes, setLiveAthletes] = useState<Record<string, FirebaseLiveAthlete>>({});
  const [liveWind, setLiveWind] = useState<CurrentWind | null>(null);

  const modeRaces = useMemo(() => catalog.filter((item) => item.public_mode === mode), [catalog, mode]);
  const matches = useMemo(
    () => [...new Map(modeRaces.map((item) => [item.match_cd, item.match_name])).entries()],
    [modeRaces],
  );
  const classes = useMemo(
    () => [...new Map(modeRaces.filter((item) => !matchCd || item.match_cd === matchCd)
      .map((item) => [item.level_cd, item.class_name])).entries()],
    [matchCd, modeRaces],
  );
  const races = useMemo(() => modeRaces.filter((item) =>
    (!matchCd || item.match_cd === matchCd) && (!levelCd || item.level_cd === levelCd))
    .sort((a, b) => ({50: 0, 10: 1, 99: 2}[a.sailfish_status] ?? 3) - ({50: 0, 10: 1, 99: 2}[b.sailfish_status] ?? 3)),
  [levelCd, matchCd, modeRaces]);

  // Catalog: fetched once on mount, no polling/retry loop - a failure
  // leaves an explanatory message and an empty page, never a request storm.
  useEffect(() => {
    publicGet<{items: CatalogRace[]}>("/public/catalog")
      .then(({items}) => {
        setCatalog(items);
        setMessage(items.length ? "" : "ยังไม่มีประเภทเรือที่ผู้ดูแลอนุญาตให้บุคคลทั่วไปดู");
      })
      .catch((error) => setMessage(`ยังเปิดหน้าสาธารณะไม่ได้: ${mapErrorMessage(error)}`));
  }, []);

  useEffect(() => {
    const validMatch = matches.some(([value]) => value === matchCd) ? matchCd : matches[0]?.[0] || "";
    if (validMatch !== matchCd) setMatchCd(validMatch);
  }, [matchCd, matches]);
  useEffect(() => {
    const validClass = classes.some(([value]) => value === levelCd) ? levelCd : classes[0]?.[0] || "";
    if (validClass !== levelCd) setLevelCd(validClass);
  }, [classes, levelCd]);
  useEffect(() => {
    const validRace = races.some((item) => item.race_cd === raceCd) ? raceCd : races[0]?.race_cd || "";
    if (validRace !== raceCd) setRaceCd(validRace);
  }, [raceCd, races]);

  const loadMeta = useCallback(async () => {
    if (!raceCd) { setMeta(null); return; }
    try {
      const next = await publicGet<PublicRaceMeta>(`/public/race?race_cd=${raceCd}`);
      setMeta(next);
      setLastReceivedAt(Date.now());
      setMessage("");
    } catch (error) {
      setMeta(null);
      setMessage(mapErrorMessage(error));
    }
  }, [raceCd]);

  useEffect(() => { void loadMeta(); }, [loadMeta]);
  // Metadata (roster/status/tracker) has no push mechanism - fixed 5s poll.
  // Live telemetry itself (positions/wind) updates instantly via the RTDB
  // subscription below, independent of this interval.
  useVisibleInterval(() => { void loadMeta(); }, 5000);

  // Live telemetry: Firebase RTDB, narrowly scoped to /live/{raceCd},
  // gated server-side by publicRaces/{raceCd} (see firebase/database.rules.json)
  // - never a blanket anonymous-read rule. Mirrors the authenticated
  // dashboard's read pattern (race-dashboard.tsx). Only subscribed while
  // this race is genuinely public+live per the catalog, so an anonymous
  // visitor never attempts (and never gets denied noise for) a private race.
  useEffect(() => {
    if (mode !== "live" || !raceCd || meta?.race.status !== "50") {
      setLiveAthletes({});
      setLiveWind(null);
      return;
    }
    const db = getFirebaseDatabase();
    const athletesRef = ref(db, `live/${raceCd}/athletes`);
    const windRef = ref(db, `live/${raceCd}/wind`);
    const unsubscribeAthletes = onValue(athletesRef, (snapshot) => {
      setLiveAthletes((snapshot.val() || {}) as Record<string, FirebaseLiveAthlete>);
      setLastReceivedAt(Date.now());
    }, () => setLiveAthletes({}));
    const unsubscribeWind = onValue(windRef, (snapshot) => {
      const value = (snapshot.val() || {}) as Record<string, FirebaseLiveWind>;
      const [, node] = Object.entries(value)[0] || [];
      setLiveWind(node ? {
        speed_knots: node.speed, direction_degree: node.heading,
        captured_at_ms: node.capturedAtMs, updated_at: new Date(node.updatedAt).toISOString(),
      } : null);
    }, () => setLiveWind(null));
    return () => { unsubscribeAthletes(); unsubscribeWind(); };
  }, [mode, raceCd, meta?.race.status]);

  const athletes: PublicAthlete[] = useMemo(() => {
    if (!meta) return [];
    if (mode === "live" && meta.race.status === "50") {
      return meta.athletes.map((roster) => {
        const node = liveAthletes[roster.team_cd];
        return {
          ...roster,
          captured_at_ms: node?.capturedAtMs ?? null,
          sog_knots: node?.speed ?? null,
          cog_degree: node?.heading ?? null,
          relative_signed_degree: null,
          relative_angle_degree: null,
          upwind_vmg_knots: null,
          vmc_knots: null,
        };
      });
    }
    return meta.athletes.map((roster) => ({
      ...roster, captured_at_ms: null, sog_knots: null, cog_degree: null,
      relative_signed_degree: null, relative_angle_degree: null, upwind_vmg_knots: null,
    }));
  }, [meta, mode, liveAthletes]);

  useEffect(() => {
    const firstTeam = athletes[0]?.team_cd || "";
    if (!athletes.some((item) => item.team_cd === teamCd)) setTeamCd(firstTeam);
  }, [athletes, teamCd]);

  // Finished-race replay/CSV data: Local PostgreSQL archive tables via the
  // existing /public/archive/athlete-history endpoint (unchanged). Live
  // races don't have a comparable time-series in the new architecture -
  // RTDB isn't queryable history, so the live athlete detail panel shows
  // current telemetry only (see `athletes` above), not a scrubbable chart.
  const loadArchiveHistory = useCallback(async () => {
    if (mode !== "history" || !raceCd || !teamCd) { setHistory([]); return; }
    try {
      const rows = await publicGet<PublicAthlete[]>(
        `/public/archive/athlete-history?race_cd=${raceCd}&team_cd=${teamCd}&sample_seconds=5`
      );
      setHistory(rows);
    } catch (error) {
      setHistory([]);
      setMessage(mapErrorMessage(error));
    }
  }, [mode, raceCd, teamCd]);

  useEffect(() => { void loadArchiveHistory(); }, [loadArchiveHistory]);

  const finishedWind: CurrentWind | null = useMemo(() => {
    const last = history.at(-1);
    if (!last || last.wind_speed_knots == null) return null;
    return {
      speed_knots: last.wind_speed_knots ?? null,
      direction_degree: last.wind_direction_degree ?? null,
      captured_at_ms: last.captured_at_ms,
      updated_at: last.captured_at_ms ? new Date(last.captured_at_ms).toISOString() : null,
    };
  }, [history]);

  const currentWind = mode === "live" ? liveWind : finishedWind;
  const selected = athletes.find((item) => item.team_cd === teamCd) || athletes[0];
  const hasLiveTelemetry = Boolean(liveWind)
    || athletes.some((item) => item.sog_knots != null || item.cog_degree != null);

  return (
    <main className="public-shell">
      <header className="public-header">
        <div className="public-brand"><span><Wind/></span><div><b>SailFish</b><small>สมาคมเรือใบแห่งประเทศไทย · ข้อมูลสาธารณะ</small></div></div>
        <div className="public-live-badge"><i/>{mode === "live" ? "การแข่งขันสด" : "ผลการแข่งขันย้อนหลัง"}</div>
      </header>
      <section className="public-hero">
        <p>ข้อมูลการแข่งขัน SAILFISH</p>
        <h1>{mode === "live" ? "ติดตามการแข่งขันสด" : "ผลการแข่งขันย้อนหลัง"}</h1>
        <span>ข้อมูลที่ผู้จัดการแข่งขันอนุญาต · ไม่มีการแสดงพิกัดเรือ</span>
      </section>
      <section className="public-filters">
        <div className="public-tabs">
          <button className={mode === "live" ? "active" : ""} onClick={() => setMode("live")}><Radio/> ถ่ายทอดสด</button>
          <button className={mode === "history" ? "active" : ""} onClick={() => setMode("history")}><Clock3/> ย้อนหลัง</button>
        </div>
        <label>รายการ<select value={matchCd} onChange={(event) => {setMatchCd(event.target.value); setLevelCd("");}}>{matches.map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label>
        <label>ประเภทเรือ<select value={levelCd} onChange={(event) => setLevelCd(event.target.value)}>{classes.map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label>
        <label>รอบ<select value={raceCd} onChange={(event) => setRaceCd(event.target.value)}>{races.map((item) => <option value={item.race_cd} key={item.race_cd}>{item.race_name || item.class_name} · {item.rounds || "—"}</option>)}</select></label>
      </section>

      {message && <div className="public-message"><Anchor/><b>{message}</b></div>}
      {meta && <>
        <section className="public-race-title">
          <div><small>{meta.race.match_name}</small><h2>{meta.race.class_name} · {meta.race.rounds}</h2><span>{meta.race.race_name}</span></div>
          <div className="public-received-at"><small><Clock3 size={12}/> ได้รับข้อมูลล่าสุดเมื่อ</small><b>{bangkokTime(lastReceivedAt)}</b></div>
          <div><b>{athletes.length}</b><small>นักกีฬา</small></div>
        </section>
        {mode === "live" && meta.race.status !== "99" && <section className={`public-track-card ${meta.tracker_status?.track_open ? "open" : ""}`}>
          <div className="public-track-summary">
            <span><Satellite/></span>
            <div><small>สถานะระบบติดตาม</small><h3>{meta.tracker_status?.track_open ? "ระบบติดตามเปิดแล้ว" : "กำลังเตรียมระบบติดตาม"}</h3></div>
          </div>
        </section>}
        {mode === "live" && meta.race.status === "50" && !hasLiveTelemetry && <div className="public-telemetry-notice">
          <Activity/>
          <div>
            <b>ยังไม่มีข้อมูลตำแหน่ง ความเร็ว หรือลมส่งเข้ามา</b>
            <span>สถานะ “ระบบติดตามเปิดแล้ว” ด้านบนเป็นสถานะอุปกรณ์ GPS เท่านั้น คนละระบบกับข้อมูลลมและความเร็วนักกีฬาที่แสดงด้านล่าง — หน้านี้จะอัปเดตให้อัตโนมัติทันทีที่มีข้อมูลส่งเข้ามา</span>
          </div>
        </div>}
        {(mode === "history" || meta.race.status === "50") && <section className="public-metrics">
          <Metric icon={<Wind/>} label="ความเร็วลม" value={`${number(currentWind?.speed_knots)} นอต`} sub={bangkokTime(currentWind?.captured_at_ms)}/>
          <Metric icon={<Compass/>} label="ทิศที่ลมพัดมา" value={`${number(currentWind?.direction_degree, 0)}°`} sub={directionName(currentWind?.direction_degree)}/>
          <Metric icon={<Activity/>} label="สถานะข้อมูล" value={freshness(currentWind?.updated_at ?? null).label} sub={mode === "live" ? "อัปเดตแบบเรียลไทม์" : "ข้อมูลสุดท้ายของรอบ"}/>
        </section>}

        {mode === "live" && meta.race.status !== "50" ? <section className="public-waiting-card">
          <Anchor/><h3>{meta.race.status === "10" ? "รอเริ่มการแข่งขัน" : "รอรอบถัดไป"}</h3>
          <p>{meta.race.status === "10" ? `${meta.race.class_name} · ${meta.race.rounds || "รอบที่กำลังเตรียม"}` : "การแข่งขันรอบนี้จบแล้ว ข้อมูลสดถูกปิดจนกว่าจะมีรอบใหม่"}</p>
        </section> : mode === "live" ? <>
          <section className="public-table-card">
            <h3>ทิศของนักกีฬาแต่ละคน</h3>
            <div className="public-table-head"><span>เลขใบเรือ</span><span>ชื่อ</span><span>COG</span><span>ความเร็ว</span></div>
            {athletes.map((item) =>
              <div className="public-table-row" key={item.team_cd}>
                <span><b>{item.sail_no || "—"}</b></span><span>{item.team_name || item.team_cd}</span>
                <span>{item.cog_degree == null ? "—" : `${number(item.cog_degree, 0)}°`}</span>
                <span>{item.sog_knots == null ? "—" : `${number(item.sog_knots)} นอต`}</span>
              </div>,
            )}
          </section>
          <LiveAthleteDetail athletes={athletes} teamCd={teamCd} onSelect={setTeamCd} selected={selected}/>
        </> : <AthleteDetail athletes={athletes} teamCd={teamCd} onSelect={setTeamCd} selected={selected} rows={history}/>}
      </>}
      <footer className="public-footer">COG เทียบทิศลมจริง แสดงค่าหลังปรับให้อยู่ระหว่าง −180° ถึง 180° · COG คือทิศทางการเคลื่อนที่ ไม่ใช่ทิศหัวเรือ</footer>
    </main>
  );
}

function Metric({icon, label, value, sub}: {icon: React.ReactNode; label: string; value: string; sub: string}) {
  return <div className="public-metric"><span>{icon}{label}</span><b>{value}</b><small>{sub}</small></div>;
}

function LiveAthleteDetail({
  athletes,
  teamCd,
  onSelect,
  selected,
}: {
  athletes: PublicAthlete[];
  teamCd: string;
  onSelect: (teamCd: string) => void;
  selected?: PublicAthlete;
}) {
  return <section className="public-history-grid">
    <aside className="public-roster"><h3>เลือกนักกีฬา</h3>{athletes.map((item) =>
      <button className={teamCd === item.team_cd ? "active" : ""} key={item.team_cd} onClick={() => onSelect(item.team_cd)}>
        <b>{item.sail_no || "—"}</b><span>{item.team_name || item.team_cd}<small>{item.nationality || "—"}</small></span>
      </button>)}
    </aside>
    <div className="public-history-panel"><h3>{selected?.team_name || "ข้อมูลนักกีฬา"}</h3>
      <div className="public-metrics compact">
        <Metric icon={<Compass/>} label="ทิศทางล่าสุด (COG)" value={`${number(selected?.cog_degree, 0)}°`} sub={bangkokTime(selected?.captured_at_ms)}/>
        <Metric icon={<Gauge/>} label="ความเร็วล่าสุด" value={`${number(selected?.sog_knots)} นอต`} sub="อัปเดตแบบเรียลไทม์"/>
      </div>
    </div>
  </section>;
}

function AthleteDetail({
  athletes,
  teamCd,
  onSelect,
  selected,
  rows,
}: {
  athletes: PublicAthlete[];
  teamCd: string;
  onSelect: (teamCd: string) => void;
  selected?: PublicAthlete;
  rows: PublicAthlete[];
}) {
  const [cursor, setCursor] = useState(Math.max(0, rows.length - 1));
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  useEffect(() => {
    setCursor(Math.max(0, rows.length - 1));
    setPlaying(false);
  }, [rows]);
  useEffect(() => {
    if (!playing || rows.length < 2) return;
    const timer = window.setInterval(() => {
      setCursor((value) => value >= rows.length - 1 ? 0 : value + 1);
    }, 1000 / speed);
    return () => window.clearInterval(timer);
  }, [playing, rows.length, speed]);
  const current = rows[cursor];
  const canScrub = rows.length > 1;
  const wrapTo180 = (value: number) => ((value + 180) % 360 + 360) % 360 - 180;
  const buoyMinusCog = (relativeSigned: number | null) => relativeSigned == null ? null : wrapTo180(-relativeSigned);
  const relative = buoyMinusCog(current?.relative_signed_degree ?? null);
  return <section className="public-history-grid">
    <aside className="public-roster"><h3>เลือกนักกีฬา</h3>{athletes.map((item) =>
      <button className={teamCd === item.team_cd ? "active" : ""} key={item.team_cd} onClick={() => onSelect(item.team_cd)}>
        <b>{item.sail_no || "—"}</b><span>{item.team_name || item.team_cd}<small>{item.nationality || "—"}</small></span>
      </button>)}
    </aside>
    <div className="public-history-panel"><h3>{selected?.team_name || "ข้อมูลนักกีฬา"}</h3>
      <div className="public-metrics compact">
        <Metric icon={<Compass/>} label="ทิศทาง (COG)" value={`${number(current?.cog_degree, 0)}°`} sub={bangkokTime(current?.captured_at_ms)}/>
        <Metric icon={<Wind/>} label="ความเร็วลม" value={`${number(current?.wind_speed_knots)} นอต`} sub={directionName(current?.wind_direction_degree)}/>
        <Metric icon={<Compass/>} label="ทิศลม" value={`${number(current?.wind_direction_degree, 0)}°`} sub="ทิศที่ลมพัดมา"/>
        <Metric icon={<Wind/>} label="COG เทียบทิศลมจริง" value={relative == null ? "—" : `${relative > 0 ? "+" : ""}${number(relative, 0)}°`} sub="คำนวณจากทิศทางและลม"/>
        <Metric icon={<Gauge/>} label="VMC" value={`${number(current?.vmc_knots)} นอต`} sub={`${rows.length} จุดข้อมูล`}/>
      </div>
      {canScrub && <div className="replay-controls">
        <button aria-label="กลับไปจุดเริ่มต้น" onClick={() => {setPlaying(false); setCursor(0);}}><RotateCcw/></button>
        <button className="play" aria-label={playing ? "หยุดชั่วคราว" : "เล่นย้อนหลัง"} onClick={() => setPlaying((value) => !value)}>{playing ? <Square/> : <Play/>}</button>
        <input
          className="timeline-input"
          aria-label="ตำแหน่งเวลาในการเล่นย้อนหลัง"
          type="range"
          min="0"
          max={rows.length - 1}
          value={cursor}
          onChange={(event) => {setPlaying(false); setCursor(Number(event.target.value));}}
        />
        <select aria-label="ความเร็วการเล่น" value={speed} onChange={(event) => setSpeed(Number(event.target.value))}>
          <option value=".5">0.5×</option><option value="1">1×</option><option value="2">2×</option><option value="5">5×</option>
        </select>
      </div>}
      <HistoryChart rows={rows} cursor={cursor}/>
    </div>
  </section>;
}

function HistoryChart({rows, cursor}: {rows: PublicAthlete[]; cursor?: number}) {
  if (!rows.length) return <div className="public-chart-empty">กำลังโหลดข้อมูลย้อนหลัง…</div>;
  const values = rows.map((row) => row.sog_knots || 0);
  const max = Math.max(...values, 1);
  const toXY = (value: number, index: number) => ({
    x: index / Math.max(values.length - 1, 1) * 100,
    y: 94 - value / max * 82,
  });
  const points = values.map((value, index) => { const p = toXY(value, index); return `${p.x},${p.y}`; }).join(" ");
  const marker = cursor != null && rows[cursor] ? toXY(values[cursor], cursor) : null;
  return <div className="public-chart">
    <div><b>ความเร็วตามเวลา</b><span>แสดงหนึ่งจุดทุก 5 วินาที</span></div>
    <svg viewBox="0 0 100 100" preserveAspectRatio="none">
      <polyline points={points}/>
      {marker && <line className="chart-cursor-line" x1={marker.x} y1="0" x2={marker.x} y2="100"/>}
      {marker && <circle className="chart-cursor-dot" cx={marker.x} cy={marker.y} r="1.8"/>}
    </svg>
  </div>;
}
