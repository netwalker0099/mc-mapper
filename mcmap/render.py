"""Render one dimension of a world into map tiles.

Per region file (512 x 512 blocks) it writes:
  r.X.Z.png      TERRAIN map, 1 px per block: the colour of the top block (averaged from the
                 game's own textures, tools/extract_colors.py), grass/leaves/water tinted by the
                 biome as in game, relief shading like an in-game map (lighter where higher than
                 the block to the north), hill shading and faint contours every 16 blocks
  r.X.Z.e.png    ELEVATION (topographic) map: hypsometric colours, hill shading, contours every 8
                 blocks (32 stronger), water by depth
  *.q.png        both at 1/4 size, for zoomed-out views
  r.X.Z.d.png    data tile read by the viewer under the mouse (RGBA, opaque):
                 R = water depth (0-127) << 1 | bit 8 of (y - min_y + 1),  G = low 8 bits of it,
                 B = index into the region's block names; (0, 0, 255) = generated but empty
  r.X.Z.json     {"blocks": [...], "biomes": [...], "biome_grid": base64 128 x 128 (one byte per
                 4 x 4 blocks, index into "biomes")}
and meta.json for the dimension. Region files that have not changed since the last run are skipped
(cache.json: size and mtime of each).

Per column: the top block is the WORLD_SURFACE heightmap (everything but air, so leaves, snow
layers and plants show as they do on an in-game map); the ground for contours and hill shading is
MOTION_BLOCKING_NO_LEAVES (trees ignored); the floor under water is OCEAN_FLOOR. The biome is read
at the top block from the section's 4 x 4 x 4 biome cells. In the Nether the floor a player can
stand on is found under the bedrock roof.
"""
import base64
import json
import math
import pathlib
import time

import numpy as np
from PIL import Image

from . import region

HERE = pathlib.Path(__file__).resolve().parent
COLORS = json.loads((HERE / "colors.json").read_text())          # block -> [r, g, b, tint kind]
BIOME_COLORS = json.loads((HERE / "biomes.json").read_text())    # biome -> grass / foliage / dry / water
SEA = 63
AIR = {"air", "cave_air", "void_air"}
WATERY = {"water", "bubble_column", "kelp", "kelp_plant", "seagrass", "tall_seagrass", "sea_pickle"}
SUFFIXES = ("_wall_hanging_sign", "_hanging_sign", "_wall_sign", "_sign", "_pressure_plate", "_fence_gate", "_fence",
            "_stairs", "_slab", "_wall", "_button", "_trapdoor", "_door", "_carpet", "_pane", "_wall_banner", "_banner")
STOPS = [  # height above sea level -> colour (hypsometric tints, like a printed topo map)
    (-64, (60, 90, 60)), (0, (88, 140, 82)), (12, (120, 165, 90)), (28, (175, 185, 110)),
    (48, (196, 170, 110)), (72, (165, 130, 95)), (100, (140, 130, 125)), (140, (205, 205, 210)), (260, (250, 250, 252)),
]
DEFAULT_BIOME = {"grass": [145, 189, 89], "foliage": [119, 171, 47], "dry": [163, 117, 70], "water": [63, 118, 228]}


def block_color(name):
    """(rgb, tint kind) for a block; blocks without their own entry borrow a related one."""
    c = COLORS.get(name)
    if c is None:
        for suf in SUFFIXES:
            if name.endswith(suf):
                base = name[: -len(suf)]
                for cand in (base, base + "_planks", base + "s", base + "_block"):
                    if cand in COLORS:
                        c = COLORS[cand]
                        break
                break
    if c is None:
        if "glass" in name:
            c = [190, 215, 222, 0]
        elif "leaves" in name:
            c = [144, 144, 144, 2]
        else:
            c = [128, 128, 128, 0]
    return c[:3], c[3]


def unpack(longs, bits, count):
    """Values packed into 64-bit longs, not spanning longs (format since 1.16)."""
    a = np.frombuffer(longs.tobytes(), dtype=np.uint64) if hasattr(longs, "tobytes") else np.array(longs, dtype=np.int64).view(np.uint64)
    per = 64 // bits
    idx = np.arange(count)
    word = a[idx // per]
    shift = ((idx % per) * bits).astype(np.uint64)
    return ((word >> shift) & np.uint64((1 << bits) - 1)).astype(np.int32)


def _entry_name(e):
    """Palette entry -> name without namespace (26.x wraps mixed-list entries in {'': v})."""
    if isinstance(e, dict) and set(e) == {""}:
        e = e[""]
    if isinstance(e, dict):         # classic {"Name", "Properties"}; 26.x stateful blocks {"id", "properties"}
        e = e.get("Name") or e.get("id") or e.get("name") or "air"
    return str(e).split(":", 1)[-1]


class Names:
    """Small per-region name table (fits one byte)."""
    def __init__(self, names=None):
        self.names = list(names or ["unknown"])
        self.ids = {n: i for i, n in enumerate(self.names)}

    def get(self, name):
        if name not in self.ids:
            if len(self.names) >= 255:
                return 0
            self.ids[name] = len(self.names)
            self.names.append(name)
        return self.ids[name]


BlockIds = Names        # older name, kept for the tests


def section_names(s, key="block_states"):
    """(palette names, palette indices or None if uniform) for a section's blocks (4096) or biomes (64)."""
    part = s.get(key) or {}
    pal = [_entry_name(p) for p in part.get("palette") or []]
    if len(pal) <= 1 or part.get("data") is None:
        return pal, None
    count = 4096 if key == "block_states" else 64
    bits = max(4, math.ceil(math.log2(len(pal)))) if key == "block_states" else max(1, math.ceil(math.log2(len(pal))))
    return pal, np.clip(unpack(part["data"], bits, count), 0, len(pal) - 1)


class ChunkReader:
    """Looks up blocks and biomes at one height per column, decoding each section once."""
    def __init__(self, c):
        self.secs = {s.get("Y"): s for s in c.get("sections") or []}
        self.cache = {}

    def _sec(self, sy, key):
        k = (sy, key)
        if k not in self.cache:
            s = self.secs.get(sy)
            self.cache[k] = section_names(s, key) if s else ([], None)
        return self.cache[k]

    def at(self, ys, key):
        """Names (list of 256, [z*16 + x]) of blocks or biomes at height ys[z*16 + x]."""
        out = ["air" if key == "block_states" else "unknown"] * 256
        for sec_y in np.unique(ys >> 4):
            pal, idx = self._sec(int(sec_y), key)
            if not pal:
                continue
            cols = np.nonzero((ys >> 4) == sec_y)[0]
            if idx is None:
                for c in cols:
                    out[c] = pal[0]
                continue
            z, x, ly = cols // 16, cols % 16, ys[cols] & 15
            if key == "block_states":
                pi = idx[(ly * 16 + z) * 16 + x]
            else:
                pi = idx[((ly >> 2) * 4 + (z >> 2)) * 4 + (x >> 2)]
            for c, p in zip(cols, pi):
                out[c] = pal[int(p)]
        return out


def nether_floor(reader: ChunkReader, roof=120):
    """Nether: the heightmaps see the bedrock roof, so find the highest block under the roof with
    air above it (where a player can stand). Lava counts as ground (the lava seas). -1 if none."""
    solid = np.zeros((128, 16, 16), dtype=bool)
    for sy in range(8):
        pal, idx = reader._sec(sy, "block_states")
        if not pal:
            continue
        air = np.array([n in AIR for n in pal])
        solid[sy * 16:sy * 16 + 16] = (not air[0]) if idx is None else ~air[idx.reshape(16, 16, 16)]
    standable = solid[:roof - 1] & ~solid[1:roof]
    rev = standable[::-1]
    return np.where(rev.any(axis=0), (roof - 2) - rev.argmax(axis=0), -1).astype(np.int32).ravel()


def chunk_columns(c, min_y, height, nether=False):
    """Per column (256, [z*16 + x]): top_y, ground_y, floor_y, top block names, biome names.
    None if the chunk is not fully generated."""
    if not str(c.get("Status", "")).endswith("full"):
        return None
    r = ChunkReader(c)
    if nether:
        top = nether_floor(r)
        ground = floor = top
    else:
        hm = c.get("Heightmaps") or {}
        ws = hm.get("WORLD_SURFACE") or hm.get("MOTION_BLOCKING")
        if ws is None:
            return None
        bits = max(1, math.ceil(math.log2(height + 1)))
        top = unpack(ws, bits, 256) + min_y - 1
        g = hm.get("MOTION_BLOCKING_NO_LEAVES") or hm.get("MOTION_BLOCKING")
        ground = unpack(g, bits, 256) + min_y - 1 if g is not None else top.copy()
        f = hm.get("OCEAN_FLOOR")
        floor = unpack(f, bits, 256) + min_y - 1 if f is not None else ground.copy()
    probe = np.maximum(top, min_y)
    return top, ground, floor, r.at(probe, "block_states"), r.at(probe, "biomes")


def render_region(path, min_y, height, nether=False):
    """Arrays for one region (512 x 512, [z][x]) and its name tables."""
    top = np.full((512, 512), min_y - 1, dtype=np.int32)
    ground, floor = top.copy(), top.copy()
    bid = np.zeros((512, 512), dtype=np.uint8)
    bio = np.zeros((512, 512), dtype=np.uint8)
    gen = np.zeros((512, 512), dtype=bool)
    blocks, biomes = Names(), Names()
    for lx, lz, _ts, c in region.chunks(path):
        cols = chunk_columns(c, min_y, height, nether)
        if cols is None:
            continue
        t, g, f, bn, wn = cols
        z0, x0 = lz * 16, lx * 16
        sl = (slice(z0, z0 + 16), slice(x0, x0 + 16))
        top[sl], ground[sl], floor[sl] = t.reshape(16, 16), g.reshape(16, 16), f.reshape(16, 16)
        bid[sl] = np.array([blocks.get(n) for n in bn], dtype=np.uint8).reshape(16, 16)
        bio[sl] = np.array([biomes.get(n) for n in wn], dtype=np.uint8).reshape(16, 16)
        gen[sl] = True
    ok = gen & (top >= min_y)          # minus empty columns (the End's void, Nether columns with no floor)
    return {"top": top, "ground": ground, "floor": floor, "bid": bid, "bio": bio, "gen": gen, "ok": ok,
            "blocks": blocks, "biomes": biomes}


# ---------------------------------------------------------------- drawing

def median3(a):
    """3x3 median (edges repeated): removes single-column spikes such as tree trunks and posts."""
    p = np.pad(a, 1, mode="edge")
    stack = np.stack([p[dy:dy + a.shape[0], dx:dx + a.shape[1]] for dy in range(3) for dx in range(3)])
    return np.median(stack, axis=0)


def _ramp(rel):
    xs = np.array([s[0] for s in STOPS], dtype=np.float32)
    out = np.empty(rel.shape + (3,), dtype=np.float32)
    for c in range(3):
        out[..., c] = np.interp(rel, xs, np.array([s[1][c] for s in STOPS], dtype=np.float32))
    return out


def _water(R):
    names = R["blocks"].names
    wet = np.isin(R["bid"], [i for i, n in enumerate(names) if n in WATERY])
    return wet, np.clip(np.where(wet, R["top"] - R["floor"], 0), 0, 127)


def _hillshade(land):
    gy, gx = np.gradient(land)
    return np.clip(1.0 + (-gx - gy) * 0.09, 0.6, 1.35)


def _contours(land, step, sea):
    band = np.floor((land - sea) / step)
    e = np.zeros(land.shape, dtype=bool)
    e[:, 1:] |= band[:, 1:] != band[:, :-1]
    e[1:, :] |= band[1:, :] != band[:-1, :]
    return e


def _rgba(rgb, ok):
    out = np.zeros(ok.shape + (4,), dtype=np.uint8)
    out[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    out[..., 3] = np.where(ok, 255, 0)
    return out


def terrain(R, sea):
    """Block colours as in game (biome tinted), relief shading like an in-game map, faint contours."""
    names, bnames = R["blocks"].names, R["biomes"].names
    lut = np.array([block_color(n)[0] for n in names], dtype=np.float32)
    kind = np.array([block_color(n)[1] for n in names], dtype=np.int8)[R["bid"]]
    rgb = lut[R["bid"]]
    bcol = [BIOME_COLORS.get(b, DEFAULT_BIOME) for b in bnames]
    for k, key in ((1, "grass"), (2, "foliage"), (3, "water"), (4, "dry")):
        m = kind == k
        if m.any():
            tint = np.array([c[key] for c in bcol], dtype=np.float32)[R["bio"][m]]
            rgb[m] = rgb[m] * tint / 255.0
    wet, depth = _water(R)
    if wet.any():                      # biome water colour, darker with depth
        wc = np.array([c["water"] for c in bcol], dtype=np.float32)[R["bio"][wet]]
        rgb[wet] = wc * (1.0 - np.minimum(depth[wet], 30) / 30.0 * 0.5)[:, None]
    top = R["top"].astype(np.float32)
    north = np.vstack([top[:1], top[:-1]])
    relief = np.where(top > north, 1.10, np.where(top < north, 0.86, 1.0))     # like the in-game map
    land = median3(np.where(wet, R["floor"], R["ground"]).astype(np.float32))
    shade = np.where(wet, 1.0, relief * (0.75 + 0.25 * _hillshade(land)))
    rgb = rgb * shade[..., None]
    c16 = _contours(land, 16, sea) & ~wet
    rgb[c16] *= 0.86
    return _rgba(rgb, R["ok"])


def elevation(R, sea):
    """Topographic: hypsometric colours by height, hill shading, contours every 8 / 32, water by depth."""
    wet, depth = _water(R)
    land = median3(np.where(wet, R["floor"], R["ground"]).astype(np.float32))
    rgb = _ramp(land - sea)
    names = R["blocks"].names
    for n, col, a in (("snow", (240, 244, 250), .75), ("snow_block", (240, 244, 250), .75), ("powder_snow", (240, 244, 250), .75),
                      ("ice", (170, 200, 240), .7), ("packed_ice", (160, 190, 235), .7), ("sand", (222, 206, 150), .55),
                      ("red_sand", (200, 120, 60), .55), ("lava", (255, 110, 20), .9), ("netherrack", (110, 45, 45), .6),
                      ("end_stone", (220, 220, 165), .6)):
        if n in names:
            m = R["bid"] == names.index(n)
            rgb[m] = rgb[m] * (1 - a) + np.array(col, dtype=np.float32) * a
    rgb *= _hillshade(land)[..., None]
    if wet.any():
        d = depth[wet].astype(np.float32)
        wc = np.stack([40 - d * 0.15, 105 - d * 0.6, 190 - d * 0.7], axis=-1)
        rgb[wet] = rgb[wet] * 0.12 + np.clip(wc, 10, 255) * 0.88
    rgb[_contours(land, 8, sea) & ~wet] *= 0.78
    rgb[_contours(land, 32, sea) & ~wet] *= 0.7
    return _rgba(rgb, R["ok"])


def data_tile(R, min_y):
    wet, depth = _water(R)
    v = np.clip(R["top"] - min_y + 1, 0, 511)
    out = np.zeros((512, 512, 4), dtype=np.uint8)
    out[..., 0] = ((depth << 1) | (v >> 8)).astype(np.uint8)
    out[..., 1] = (v & 255).astype(np.uint8)
    out[..., 2] = R["bid"]
    out[..., 3] = 255
    out[~R["ok"]] = (0, 0, 0, 255)                 # not generated
    out[R["gen"] & ~R["ok"]] = (0, 0, 255, 255)    # generated but empty (void / no floor)
    return out


def sea_level(min_y, nether):
    return 32 if nether else SEA if min_y < 0 else 50


def _render_one(args):
    """Worker: render one region file into its output files. Returns (name, rx, rz, drawn)."""
    f, out_dir, min_y, height, nether = args
    f, out_dir = pathlib.Path(f), pathlib.Path(out_dir)
    rx, rz = region.region_coords(f)
    R = render_region(f, min_y, height, nether)
    if not R["gen"].any():
        return f.name, rx, rz, False
    sea = sea_level(min_y, nether)
    stem = out_dir / f"r.{rx}.{rz}"
    for suffix, img in (("", terrain(R, sea)), (".e", elevation(R, sea))):
        im = Image.fromarray(img, "RGBA")
        im.save(f"{stem}{suffix}.png", optimize=True)
        im.resize((128, 128), Image.LANCZOS).save(f"{stem}{suffix}.q.png", optimize=True)
    Image.fromarray(data_tile(R, min_y), "RGBA").save(f"{stem}.d.png", optimize=True)
    grid = np.ascontiguousarray(R["bio"][2::4, 2::4]).tobytes()          # one biome per 4 x 4 blocks
    pathlib.Path(f"{stem}.json").write_text(json.dumps(
        {"blocks": R["blocks"].names, "biomes": R["biomes"].names, "biome_grid": base64.b64encode(grid).decode()},
        separators=(",", ":")))
    return f.name, rx, rz, True


def plan_dimension(region_dir, out_dir, force=False):
    """What a render would do: (region files to draw, regions already drawn, stamps, cache)."""
    region_dir, out_dir = pathlib.Path(region_dir), pathlib.Path(out_dir)
    cache_f = out_dir / "cache.json"
    cache = json.loads(cache_f.read_text()) if cache_f.exists() and not force else {}
    regions, todo, stamps = [], [], {}
    for f in sorted(region_dir.glob("r.*.*.mca")):
        st = f.stat()
        if st.st_size < 8192:
            continue
        rx, rz = region.region_coords(f)
        stamps[f.name] = [st.st_size, int(st.st_mtime)]
        hit = cache.get(f.name)
        if hit and hit[:2] == stamps[f.name] and (len(hit) > 2 and hit[2] == 0 or (out_dir / f"r.{rx}.{rz}.e.png").exists()):
            if len(hit) < 3 or hit[2]:
                regions.append([rx, rz])
        else:
            todo.append(f)
    return todo, regions, stamps, cache


def render_dimension(region_dir, out_dir, *, label, min_y=-64, height=384, spawn=None, force=False, log=print,
                     workers=None, progress=None):
    """Render changed regions in parallel (WORKERS env, default up to 4). progress() is called
    after each region. Returns (meta, regions drawn this run, seconds)."""
    import concurrent.futures
    import os
    region_dir, out_dir = pathlib.Path(region_dir), pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_f, meta_f = out_dir / "cache.json", out_dir / "meta.json"
    nether = "nether" in label.lower()
    t0 = time.time()
    todo, regions, stamps, cache = plan_dimension(region_dir, out_dir, force)
    if not workers:                 # a Docker CPU quota does not show in the CPU count: set WORKERS there
        workers = int(os.environ.get("WORKERS", 0)) or min(4, os.cpu_count() or 1)
    workers = max(1, min(workers, len(todo) or 1, 61))
    done = 0
    with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as ex:
        for name, rx, rz, drawn in ex.map(_render_one, [(str(f), str(out_dir), min_y, height, nether) for f in todo]):
            cache[name] = stamps[name] + [1 if drawn else 0]      # remember empty regions too
            if drawn:
                regions.append([rx, rz])
            done += 1
            if progress:
                progress()
            if done % 10 == 0:          # keep progress if the run is interrupted
                cache_f.write_text(json.dumps(cache))
    seconds = time.time() - t0
    meta = {"label": label, "min_y": min_y, "height": height, "sea": sea_level(min_y, nether), "regions": sorted(regions),
            "spawn": spawn, "rendered": time.strftime("%Y-%m-%d %H:%M"), "contours": [8, 32], "styles": ["terrain", "elevation"]}
    meta_f.write_text(json.dumps(meta, separators=(",", ":")))
    cache_f.write_text(json.dumps(cache))
    log(f"{label}: {len(regions)} regions, {done} re-rendered in {seconds:.1f}s with {workers} workers", flush=True)
    return meta, done, seconds
