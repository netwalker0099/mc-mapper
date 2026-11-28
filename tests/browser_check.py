"""Drive the viewer in real Edge (Playwright, channel msedge) against devserver.py:
loads the page under the strict CSP, collects console errors and CSP violations, moves the mouse
to known blocks and checks the readout against heights read straight from the region file,
clicks to copy /tp, zooms, switches world, and saves screenshots.
    python tests/browser_check.py [base_url] [shots_dir]"""
import pathlib
import sys

import numpy as np
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mcmap import render  # noqa: E402

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8766/"
SHOTS = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else ROOT / "out" / "shots")
SHOTS.mkdir(parents=True, exist_ok=True)

# ground truth for a few blocks of the kids world (region 0,0), straight from the .mca
R = render.render_region(ROOT / "testdata/minecraft-kids/data/world/dimensions/minecraft/overworld/region/r.0.0.mca", -64, 384)
wet, depth = render._water(R)
probes = [(100, 100), (300, 50), (20, 400), (450, 450)]
truth = {(x, z): (int(R["top"][z, x]), R["blocks"].names[R["bid"][z, x]].replace("_", " "), int(depth[z, x]),
                  R["biomes"].names[R["bio"][z, x]].replace("_", " ")) for x, z in probes}

errors, fails = [], 0
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    pg = b.new_page(viewport={"width": 1400, "height": 900}, device_scale_factor=1)
    pg.on("console", lambda m: errors.append(f"console {m.type}: {m.text}") if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    # centre on region 0,0 of the kids world at scale 1: block (x,z) is at canvas centre + (x-256, z-256)
    pg.on("response", lambda r: errors.append(f"HTTP {r.status}: {r.url}") if r.status >= 400 else None)
    pg.goto(BASE + "#kids/overworld/256/256/1")
    pg.wait_for_timeout(1500)
    box = pg.locator("#map").bounding_box()
    cxp, czp = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    for (x, z), (y, name, depth, biome) in truth.items():
        pg.mouse.move(cxp + (x - 256) + 0.5, czp + (z - 256) + 0.5)
        pg.wait_for_timeout(400)
        txt = pg.inner_text("#readout")
        good = f"X {x}" in txt and f"Y {y}" in txt and f"Z {z}" in txt and name in txt and (depth == 0 or f"{depth} deep" in txt) and biome in txt.lower()
        fails += not good
        print(("PASS " if good else "FAIL ") + f"({x},{z}) expected Y {y} {name}{' water ' + str(depth) if depth else ''} in {biome} | got {txt!r}")
    pg.screenshot(path=str(SHOTS / "kids-1x.png"))
    # click copies /tp (clipboard may be denied headless: check the readout's data instead)
    tp = pg.eval_on_selector("#readout", "e => e.dataset.tp")
    print(("PASS " if tp and tp.startswith("/tp @s ") else "FAIL ") + f"tp command: {tp}")
    # zoom in on the mouse, then out to the quarter tiles
    for _ in range(6):
        pg.mouse.wheel(0, -100)
    pg.wait_for_timeout(600)
    pg.screenshot(path=str(SHOTS / "kids-zoomed.png"))
    for _ in range(14):
        pg.mouse.wheel(0, 100)
    pg.wait_for_timeout(800)
    pg.screenshot(path=str(SHOTS / "kids-out.png"))
    print("hash after zoom:", pg.evaluate("location.hash"))
    # world switch
    pg.select_option("#world", "public")
    pg.wait_for_timeout(1200)
    pg.check("#grid")
    pg.wait_for_timeout(500)
    pg.screenshot(path=str(SHOTS / "public.png"))
    sc = float(pg.evaluate("location.hash").split("/")[-1])
    print(("PASS " if sc > 0.5 else "FAIL ") + f"world switch fits the explored area (scale {sc})")
    fails += sc <= 0.5
    print("info:", pg.inner_text("#info"))
    b.close()
print("\n".join(errors) or "no console errors or CSP violations")
print("RESULT:", "ok" if not fails and not errors else f"{fails} failed, {len(errors)} errors")
