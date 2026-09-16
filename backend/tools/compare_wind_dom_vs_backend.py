"""Compare the SailFish compass DOM value against our backend's raw decode, live, side by side.

Reads BOTH sources in the same loop iteration:
  - DOM:     document.querySelector('[data-compassvalue]') on the real chart_trac.html page,
             via a real headless Chrome (Playwright) - same value the extension (content.js)
             scrapes, no math applied on our side.
  - BACKEND: GET /sf-admin/api/app-api/match/race/live2/getRaceDatas for the same raceCd,
             decoded with the exact same app.decoder.normalize_wind() the collector uses.

Usage:
    pip install playwright httpx
    playwright install chromium
    python3 compare_wind_dom_vs_backend.py <raceCd> [--interval 3] [--count 20]

Run this on a machine with normal internet access - it needs to download/launch a real
Chromium browser, which isn't possible from the sandboxed tool environment this was written in.
"""

import argparse
import asyncio
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.decoder import decode_snapshot_result, normalize_wind  # noqa: E402

SAILFISH_BASE_URL = "https://www.saill.cn"


async def read_backend(client: httpx.AsyncClient, race_cd: str) -> dict | None:
    now_ms = int(time.time() * 1000)
    response = await client.get(
        "/sf-admin/api/app-api/match/race/live2/getRaceDatas",
        params={"raceCd": race_cd, "time": now_ms},
    )
    response.raise_for_status()
    snapshot = decode_snapshot_result(response.json()["result"])
    instruments = [
        item for item in (snapshot.get("windInstrumentList") or [])
        if item.get("windInstrumentCd")
    ]
    if not instruments:
        return None
    main = next((i for i in instruments if str(i.get("rollType")).lower() == "main"), instruments[0])
    return normalize_wind(main)


async def read_dom(page, race_cd: str) -> str | None:
    try:
        return await page.eval_on_selector(
            "[data-compassvalue]",
            "el => el.getAttribute('data-compassvalue')",
        )
    except Exception:
        return None


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("race_cd")
    parser.add_argument("--interval", type=float, default=3.0, help="seconds between samples")
    parser.add_argument("--count", type=int, default=20, help="number of samples to take")
    args = parser.parse_args()

    from playwright.async_api import async_playwright  # deferred: only needed here

    url = (
        f"{SAILFISH_BASE_URL}/sf-admin/html/race/live/chart_trac.html"
        f"?raceCd={args.race_cd}"
    )

    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()
        await page.goto(url)
        await page.wait_for_timeout(3000)

        async with httpx.AsyncClient(
            base_url=SAILFISH_BASE_URL,
            headers={"Accept-Language": "en"},
            timeout=15,
        ) as client:
            print(f"{'time':<10} {'DOM (deg#kt)':<22} {'BACKEND deg':>12} {'BACKEND kt':>11} {'age_s':>7}")
            for _ in range(args.count):
                now_label = time.strftime("%H:%M:%S")
                dom_value, backend_wind = await asyncio.gather(
                    read_dom(page, args.race_cd),
                    read_backend(client, args.race_cd),
                )
                if backend_wind:
                    deg = backend_wind.get("direction_degree")
                    spd = backend_wind.get("speed_knots")
                    captured = backend_wind.get("captured_at_ms") or 0
                    age_s = (int(time.time() * 1000) - captured) / 1000
                    print(f"{now_label:<10} {str(dom_value):<22} {deg:>12.2f} {spd:>11.2f} {age_s:>7.1f}")
                else:
                    print(f"{now_label:<10} {str(dom_value):<22} {'(no wind data)':>12}")
                await asyncio.sleep(args.interval)

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
