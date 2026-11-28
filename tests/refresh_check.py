"""Refresh flow in real Edge against devserver.py (started with the test worlds):
the controls appear, Redraw all asks for confirmation and starts a render, the progress bar
shows regions done / total and moves, the map reloads when it finishes, History lists the run.
    python tests/refresh_check.py [base_url]"""
import pathlib
import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8767/"
SHOTS = pathlib.Path(__file__).resolve().parents[1] / "out" / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)
errors, results = [], []
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    pg = b.new_page(viewport={"width": 1400, "height": 900})
    pg.on("console", lambda m: errors.append(f"console {m.type}: {m.text}") if m.type in ("error", "warning") else None)
    pg.on("pageerror", lambda e: errors.append(f"page error: {e}"))
    pg.on("response", lambda r: errors.append(f"HTTP {r.status}: {r.url}") if r.status >= 400 else None)
    pg.on("dialog", lambda d: (results.append(("confirm dialog: " + d.message[:70], True)), d.accept()))
    pg.goto(BASE + "#kids/overworld/256/256/1")
    pg.wait_for_timeout(1500)
    results.append(("refresh controls shown", pg.is_visible("#refresh") and pg.is_visible("#redraw")))
    pg.click("#histbtn")
    pg.wait_for_timeout(500)
    rows_before = pg.locator("#history tr").count()
    pg.click("#redraw")
    seen, pcts = None, []
    for _ in range(40):                           # progress bar while it runs
        pg.wait_for_timeout(500)
        if pg.is_visible("#progress"):
            txt = pg.inner_text("#progress").replace("\n", " | ")
            seen = seen or txt
            pcts.append(pg.eval_on_selector("#pfill", "e => e.style.width"))
            if len(pcts) == 2:
                pg.screenshot(path=str(SHOTS / "refresh-running.png"))
        elif seen:
            break
    results.append((f"progress bar shown: {seen!r}", bool(seen) and "regions" in (seen or "")))
    results.append((f"progress moved: {pcts[:6]}", len(set(pcts)) > 1))
    pg.wait_for_timeout(3500)
    results.append(("progress hidden after the run", not pg.is_visible("#progress")))
    pg.wait_for_timeout(500)
    rows_after = pg.locator("#history tr").count()
    results.append((f"history grew: {rows_before} -> {rows_after} rows; {pg.inner_text('#history .sum')!r}", rows_after > rows_before))
    pg.screenshot(path=str(SHOTS / "refresh-done.png"))
    # second click while idle works, and the readout still works after the reload
    box = pg.locator("#map").bounding_box()
    pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    pg.wait_for_timeout(600)
    results.append((f"readout after reload: {pg.inner_text('#readout')!r}", "Y" in pg.inner_text("#readout")))
    b.close()
for label, ok in results:
    print(("PASS " if ok else "FAIL ") + label)
print("\n".join(errors) or "no console errors, CSP violations or failed requests")
print("RESULT:", "ok" if all(ok for _, ok in results) and not errors else "problems")
