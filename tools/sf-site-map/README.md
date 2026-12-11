# sf-site-map — read-only crawl of SailFish (www.saill.cn)

Produces `../../sailfish-site-map/` (menus, DOM selectors, API catalog, screenshots).
Run everything from a scratch directory **outside the repo** (it writes `session.json` with a live token).

```bash
python3 -m venv pwenv && pwenv/bin/pip install playwright && pwenv/bin/playwright install chromium
python3 <repo>/tools/sf-site-map/recon.py            # login + menu tree -> session.json, list-menus.json, get-permission-info.json
# download /sf-admin/ bundle + all chunks into dl/admin (chunk map is inline in /sf-admin/ index.html)
python3 -I <repo>/tools/sf-site-map/static_analyze.py dl/admin static.json
pwenv/bin/python -I <repo>/tools/sf-site-map/crawl.py "$PWD/out" "$PWD/session.json" <matchCd> <finished raceCd> admin
pwenv/bin/python -I <repo>/tools/sf-site-map/crawl.py "$PWD/out" "$PWD/session.json" <matchCd> <finished raceCd> public
python3 -I <repo>/tools/sf-site-map/build_report.py "$PWD" <repo>/sailfish-site-map
```

Safety: `crawl.py` aborts every non-GET request to saill.cn except login/refresh and the
public `event/list` query, only clicks Add/View-type buttons (never submits), and stores
response *shapes*, not values. Use a **finished** race for the race-control pages.
`ONLY=name1,name2` limits a run to some pages; modes `admin2`/`public2` are merged over
`admin`/`public` by `build_report.py`.

## Live-track app (`appX.min.js`)

The track page script is eval-packed (HippoJs). `unpack_hippo.py` decodes it with pure string
processing — nothing from the packed file is executed:

```bash
python3 -I <repo>/tools/sf-site-map/unpack_hippo.py appX.min.js appX.unpacked.js
```
