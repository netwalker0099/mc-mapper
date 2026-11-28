"""Render Minecraft worlds into topographic map tiles.

  python -m mcmap OUT_DIR NAME=WORLD_DIR [NAME=WORLD_DIR ...] [--force]

WORLD_DIR is the world folder (with level.dat). Every dimension that has region files is
rendered to OUT_DIR/NAME/<dimension>/; OUT_DIR/index.json lists them for the viewer.
Only changed region files are re-rendered unless --force.
"""
import gzip
import json
import pathlib
import sys
import time

from . import nbt
from .render import render_dimension

DIMS = [("overworld", "Overworld", -64, 384), ("the_nether", "Nether", 0, 256), ("the_end", "The End", 0, 256)]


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


def main(argv):
    force = "--force" in argv
    args = [a for a in argv if a != "--force"]
    if len(args) < 2:
        sys.exit(__doc__)
    out = pathlib.Path(args[0])
    index_f = out / "index.json"
    index = json.loads(index_f.read_text()) if index_f.exists() else {"worlds": []}
    by_name = {w["name"]: w for w in index["worlds"]}
    for spec in args[1:]:
        name, _, path = spec.partition("=")
        world = pathlib.Path(path)
        info = level_info(world)
        dims = []
        for key, label, min_y, height in DIMS:
            rd = region_dir(world, key)
            if not rd:
                continue
            render_dimension(rd, out / name / key, label=f"{name} · {label}", min_y=min_y, height=height,
                             spawn=info.get("spawn") if key == "overworld" else None, force=force)
            dims.append({"key": key, "label": label})
        by_name[name] = {"name": name, "version": info.get("version"), "dims": dims}
        write_index(out, by_name)       # after each world, so finished worlds show while others render


def write_index(out, by_name):
    index = {"worlds": sorted(by_name.values(), key=lambda w: w["name"]), "updated": time.strftime("%Y-%m-%d %H:%M")}
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "index.json.tmp"
    tmp.write_text(json.dumps(index, indent=1))
    tmp.replace(out / "index.json")


if __name__ == "__main__":
    main(sys.argv[1:])
