"""Render Minecraft worlds into map tiles.

  python -m mcmap OUT_DIR NAME=WORLD_DIR [NAME=WORLD_DIR ...] [--force] [--trigger=nightly|manual|startup]

WORLD_DIR is the world folder (with level.dat). Every dimension that has region files is
rendered to OUT_DIR/NAME/<dimension>/; OUT_DIR/index.json lists them for the viewer.
Only changed region files are re-rendered unless --force.

While it runs, OUT_DIR/status.json says how far it is (regions done of the total found by a
planning pass first, the current world and dimension, an ETA); every run is added to
OUT_DIR/history.json (last 60: when, what started it, how long, per world and dimension).
"""
import datetime
import gzip
import json
import pathlib
import sys
import time

from . import nbt
from .render import plan_dimension, render_dimension

DIMS = [("overworld", "Overworld", -64, 384), ("the_nether", "Nether", 0, 256), ("the_end", "The End", 0, 256)]
HISTORY_KEEP = 60


def level_info(world: pathlib.Path) -> dict:
    try:
        lvl = nbt.load(gzip.decompress((world / "level.dat").read_bytes()))
    except Exception:
        return {}
    d = lvl.get("Data", lvl)
    sp = d.get("spawn") or {}
    pos = sp.get("pos") or [d.get("SpawnX"), d.get("SpawnY"), d.get("SpawnZ")]
    return {"version": (d.get("Version") or {}).get("Name"), "level": d.get("LevelName"),
            "spawn": pos if None not in pos else None}


def region_dir(world: pathlib.Path, dim: str):
    for p in (world / "dimensions" / "minecraft" / dim / "region",                        # 26.x layout
              world / {"overworld": "region", "the_nether": "DIM-1/region", "the_end": "DIM1/region"}[dim]):
        if p.is_dir() and any(p.glob("r.*.*.mca")):
            return p
    return None


def now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def write_json(path: pathlib.Path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(path)


class Status:
    """status.json for the viewer's progress bar (written at most every 2 s, and at the end)."""
    def __init__(self, out: pathlib.Path, trigger: str, force: bool, total: int):
        self.f, self.t0, self.last = out / "status.json", time.time(), 0.0
        self.s = {"state": "running", "trigger": trigger, "force": force, "started": now_iso(),
                  "done": 0, "total": total, "current": "planning", "eta_seconds": None}
        self.write(True)

    def write(self, now=False):
        if now or time.time() - self.last >= 2:
            el = time.time() - self.t0
            d, t = self.s["done"], self.s["total"]
            self.s.update(elapsed_seconds=round(el), updated=now_iso(),
                          percent=round(100 * d / t, 1) if t else 100.0,
                          eta_seconds=round(el / d * (t - d)) if d and t > d else (0 if t and d >= t else None))
            write_json(self.f, self.s)
            self.last = time.time()

    def current(self, label):
        self.s["current"] = label
        self.write(True)

    def step(self):
        self.s["done"] += 1
        self.write()

    def finish(self, ok, error=None):
        self.s.update(state="idle" if ok else "failed", finished=now_iso(), current=None, error=error)
        self.write(True)


def main(argv):
    force = "--force" in argv
    trigger = next((a.split("=", 1)[1] for a in argv if a.startswith("--trigger=")), "manual")
    args = [a for a in argv if not a.startswith("--")]
    if len(args) < 2:
        sys.exit(__doc__)
    out = pathlib.Path(args[0])
    out.mkdir(parents=True, exist_ok=True)
    index_f = out / "index.json"
    index = json.loads(index_f.read_text()) if index_f.exists() else {"worlds": []}
    by_name = {w["name"]: w for w in index["worlds"]}

    # planning pass: what will be drawn, so the progress bar has a real total
    jobs = []
    for spec in args[1:]:
        name, _, path = spec.partition("=")
        world = pathlib.Path(path)
        info = level_info(world)
        for key, label, min_y, height in DIMS:
            rd = region_dir(world, key)
            if rd:
                todo = plan_dimension(rd, out / name / key, force)[0]
                jobs.append((name, world, info, key, label, min_y, height, rd, len(todo)))
    status = Status(out, trigger, force, sum(j[-1] for j in jobs))
    run = {"started": status.s["started"], "trigger": trigger, "force": force, "parts": []}
    t0 = time.time()
    try:
        dims_by_world = {}
        for name, world, info, key, label, min_y, height, rd, _n in jobs:
            status.current(f"{name} · {label}")
            meta, done, seconds = render_dimension(rd, out / name / key, label=f"{name} · {label}", min_y=min_y, height=height,
                                                   spawn=info.get("spawn") if key == "overworld" else None, force=force,
                                                   progress=status.step)
            run["parts"].append({"world": name, "dim": key, "rendered": done, "regions": len(meta["regions"]),
                                 "seconds": round(seconds, 1)})
            dims_by_world.setdefault(name, []).append({"key": key, "label": label})
            by_name[name] = {"name": name, "version": info.get("version"), "dims": dims_by_world[name]}
            write_index(out, by_name)   # after each dimension, so finished ones show while others render
        ok, err = True, None
    except Exception as e:              # recorded for the viewer, then re-raised for the log
        ok, err = False, f"{type(e).__name__}: {e}"
        raise
    finally:
        status.finish(ok, err)
        run.update(finished=status.s["finished"], seconds=round(time.time() - t0, 1), ok=ok, error=err,
                   rendered=sum(p["rendered"] for p in run["parts"]), total=status.s["total"])
        hist_f = out / "history.json"
        hist = json.loads(hist_f.read_text()) if hist_f.exists() else []
        write_json(hist_f, (hist + [run])[-HISTORY_KEEP:])


def write_index(out, by_name):
    write_json(out / "index.json", {"worlds": sorted(by_name.values(), key=lambda w: w["name"]),
                                    "updated": time.strftime("%Y-%m-%d %H:%M")})


if __name__ == "__main__":
    main(sys.argv[1:])
