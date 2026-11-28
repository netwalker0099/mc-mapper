"""Check the live Maps tab in gameadmin (https://gameadmin.weareninjas.org/maps/) in real Edge:
signs in with the panel's basic auth (GAMEADMIN_PASSWORD from the Homelab .env, never printed),
loads every world and dimension, hovers the map and checks the readout shows coordinates and a
block, collects console errors / CSP violations / failed requests, and saves screenshots.
    python tests/live_check.py [env_file] [shots_dir]"""
import pathlib
import re
import sys

from playwright.sync_api import sync_playwright

ENV = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else r"F:\Claude-Dev\Homelab\.env")
SHOTS = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else pathlib.Path(__file__).resolve().parents[1] / "out" / "live")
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
    pg.on("response", lambda r: errors.append(f"HTTP {r.status}: {r.url}") if r.status >= 400 else None)
    pg.goto("https://gameadmin.weareninjas.org/")
    results.append(("panel links to maps", pg.locator('a[href="/maps/"]').count() > 0))
    pg.wait_for_timeout(1000)
    panel_errors = len(errors)          # the panel page itself (e.g. its missing favicon) is not the maps tab
    if panel_errors:
        print("note, panel page (not maps):", "; ".join(errors))
        errors.clear()
    pg.goto("https://gameadmin.weareninjas.org/maps")          # redirect to /maps/
    pg.wait_for_timeout(2500)
    results.append(("back link to the panel", pg.locator('a[href="/"]').count() > 0))
    worlds = pg.eval_on_selector_all("#world option", "o => o.map(x => x.value)")
    box = pg.locator("#map").bounding_box()
    for w in worlds:
        pg.select_option("#world", w)
        pg.wait_for_timeout(1500)
        dims = pg.eval_on_selector_all("#dim option", "o => o.map(x => x.value)")
        for d in dims:
            pg.select_option("#dim", d)
            pg.wait_for_timeout(2500)
            # hover a grid of points; at least one should land on rendered ground
            seen = None
            for fx in (0.5, 0.4, 0.6, 0.3, 0.7):
                for fy in (0.5, 0.4, 0.6):
                    pg.mouse.move(box["x"] + box["width"] * fx, box["y"] + box["height"] * fy)
                    pg.wait_for_timeout(500)
                    txt = pg.inner_text("#readout")
                    if re.search(r"X -?\d+ Y -?\d+ Z -?\d+|\bvoid\b|no floor", txt):
                        seen = txt.replace("\n", " | ")
                        break
                if seen:
                    break
            good = bool(seen) and (d != "overworld" or "biome" in seen or "void" in seen)
            results.append((f"{w} / {d}: readout {seen or pg.inner_text('#readout')!r} · {pg.inner_text('#info')}", good))
            pg.screenshot(path=str(SHOTS / f"{w}-{d}.png"))
            if d == "overworld":            # the elevation style too
                pg.select_option("#style", "elevation")
                pg.wait_for_timeout(2000)
                pg.screenshot(path=str(SHOTS / f"{w}-{d}-elevation.png"))
                pg.select_option("#style", "terrain")
                pg.wait_for_timeout(800)
    b.close()
for label, ok in results:
    print(("PASS " if ok else "FAIL ") + label)
print("\n".join(errors) or "no console errors, CSP violations or failed requests")
print("RESULT:", "ok" if all(ok for _, ok in results) and not errors else "problems")
