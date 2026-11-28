"""Live Refresh in gameadmin (https://gameadmin.weareninjas.org/maps/) in real Edge: signs in with
the panel's basic auth (GAMEADMIN_PASSWORD from the Homelab .env, never printed), clicks Refresh
(changed regions only), follows the progress bar until the run ends and checks History grew.
    python tests/live_refresh_check.py [env_file]"""
import pathlib
import sys

from playwright.sync_api import sync_playwright

ENV = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else r"F:\Claude-Dev\Homelab\.env")
SHOTS = pathlib.Path(__file__).resolve().parents[1] / "out" / "live"
SHOTS.mkdir(parents=True, exist_ok=True)
env = dict(l.split("=", 1) for l in ENV.read_text(encoding="utf-8").splitlines() if "=" in l and not l.startswith("#"))
pw = env["GAMEADMIN_PASSWORD"].strip().strip('"')

errors, results = [], []
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    ctx = b.new_context(viewport={"width": 1500, "height": 950}, http_credentials={"username": "rtaylor", "password": pw})
    pg = ctx.new_page()
    pg.on("console", lambda m: errors.append(f"console {m.type}: {m.text}") if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    pg.on("response", lambda r: errors.append(f"HTTP {r.status}: {r.url}") if r.status >= 400 and "status.json" not in r.url
          and "history.json" not in r.url else None)          # both are absent until the first run
    pg.goto("https://gameadmin.weareninjas.org/maps/#public/overworld")
    pg.wait_for_timeout(2500)
    results.append(("refresh controls shown", pg.is_visible("#refresh") and pg.is_visible("#redraw")))
    pg.click("#histbtn")
    pg.wait_for_timeout(800)
    rows_before = pg.locator("#history tr").count()
    with pg.expect_response(lambda r: r.url.endswith("/api/maps/refresh")) as resp:
        pg.click("#refresh")
    results.append((f"POST /api/maps/refresh answered {resp.value.status}", resp.value.status == 200))
    seen, pcts = None, []
    for _ in range(360):                                    # up to 6 minutes
        pg.wait_for_timeout(1000)
        if pg.is_visible("#progress"):
            txt = pg.inner_text("#progress").replace("\n", " | ")
            if "regions" in txt and not seen:
                seen = txt
                pg.screenshot(path=str(SHOTS / "refresh-running.png"))
            pcts.append(pg.eval_on_selector("#pfill", "e => e.style.width"))
        elif pcts:
            break
    results.append((f"progress bar shown: {seen!r}", bool(pcts)))
    pg.wait_for_timeout(3000)
    rows_after = pg.locator("#history tr").count()
    results.append((f"history grew: {rows_before} -> {rows_after} rows; {pg.inner_text('#history .sum')!r}",
                    rows_after > max(rows_before, 1)))
    pg.screenshot(path=str(SHOTS / "refresh-done.png"))
    b.close()
for label, ok in results:
    print(("PASS " if ok else "FAIL ") + label)
print("\n".join(errors) or "no console errors, CSP violations or failed requests")
print("RESULT:", "ok" if all(ok for _, ok in results) and not errors else "problems")
