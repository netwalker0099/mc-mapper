"""Render one dimension of a world into map tiles.

Per region file (512 x 512 blocks) it writes:
  r.X.Z.png    topographic map, 1 px per block: elevation colours, hill shading, contour lines
               every 8 blocks (every 32 stronger), water shaded by depth, a few block types
               (snow, sand, ice, lava) tinted so they read on the map
  r.X.Z.q.png  the same at 1/4 size, for zoomed-out views
  r.X.Z.d.png  data tile read by the viewer under the mouse (RGBA, opaque):
               R = water depth (0-127) << 1 | bit 8 of (y - min_y + 1),  G = low 8 bits of it,
               B = index into r.X.Z.json (that region's list of top-block names), A = 255
and meta.json for the dimension. Regions whose .mca has not changed since the last run are
skipped (cache.json holds each file's size and mtime).

Heights come from the chunk heightmaps: MOTION_BLOCKING_NO_LEAVES (ground or water surface,
trees ignored) and OCEAN_FLOOR (solid ground under water). The top block is looked up in the
section palette at that height. Chunks that are not fully generated are left transparent.
"""
import json
import math
import pathlib
import time

import numpy as np
from PIL import Image

from . import region

SEA = 63
BLOCK_TINT = {          # top block -> RGB laid over the elevation colour (strength in TINT_ALPHA)
    "snow": (240, 244, 250), "snow_block": (240, 244, 250), "powder_snow": (240, 244, 250),
    "ice": (170, 200, 240), "packed_ice": (160, 190, 235), "blue_ice": (130, 170, 235),
    "sand": (222, 206, 150), "red_sand": (200, 120, 60), "sandstone": (215, 200, 145),
    "gravel": (150, 145, 140), "lava": (255, 110, 20), "magma_block": (190, 70, 20),
    "mycelium": (130, 110, 130), "podzol": (120, 90, 50), "mud": (90, 75, 60),
    "terracotta": (160, 95, 65), "netherrack": (110, 45, 45), "end_stone": (220, 220, 165),
    "dirt_path": (150, 125, 75), "farmland": (110, 80, 45), "stone": (128, 128, 128),
}
TINT_ALPHA = {"lava": 0.9, "snow": 0.75, "snow_block": 0.75, "powder_snow": 0.75, "ice": 0.7, "packed_ice": 0.7,
              "blue_ice": 0.7, "sand": 0.55, "red_sand": 0.55, "end_stone": 0.6, "netherrack": 0.6}
FLUIDS = {"water", "bubble_column", "kelp", "kelp_plant", "seagrass", "tall_seagrass"}
STOPS = [  # height above sea level -> colour (hypsometric tints, like a printed topo map)
    (-64, (60, 90, 60)), (0, (88, 140, 82)), (12, (120, 165, 90)), (28, (175, 185, 110)),
    (48, (196, 170, 110)), (72, (165, 130, 95)), (100, (140, 130, 125)), (140, (205, 205, 210)), (260, (250, 250, 252)),
]


def _ramp(rel):
    xs = np.array([s[0] for s in STOPS], dtype=np.float32)
    out = np.empty(rel.shape + (3,), dtype=np.float32)
    for c in range(3):
        out[..., c] = np.interp(rel, xs, np.array([s[1][c] for s in STOPS], dtype=np.float32))
    return out


def unpack(longs, bits, count):
    """Values packed into 64-bit longs, not spanning longs (format since 1.16)."""
    a = np.frombuffer(longs.tobytes(), dtype=np.uint64) if hasattr(longs, "tobytes") else np.array(longs, dtype=np.int64).view(np.uint64)
    per = 64 // bits
    idx = np.arange(count)
    word = a[idx // per]
    shift = ((idx % per) * bits).astype(np.uint64)
    return ((word >> shift) & np.uint64((1 << bits) - 1)).astype(np.int32)


def _entry_name(e):
    """Palette entry -> block name without namespace (26.x wraps mixed-list entries in {'': v})."""
    if isinstance(e, dict) and set(e) == {""}:
        e = e[""]
    if isinstance(e, dict):
        e = e.get("Name", "air")
    return str(e).split(":", 1)[-1]


class BlockIds:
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


AIR = {"air", "cave_air", "void_air"}


def section_names(s):
    """(palette names, 4096 palette indices or None if the section is one block) for a section."""
    bs = s.get("block_states") or {}
    pal = [_entry_name(p) for p in bs.get("palette") or []]
    if len(pal) <= 1 or bs.get("data") is None:
        return pal, None
    return pal, np.clip(unpack(bs["data"], max(4, math.ceil(math.log2(len(pal)))), 4096), 0, len(pal) - 1)


def nether_columns(c, blocks: BlockIds, roof=120):
    """Nether: the heightmaps see the bedrock roof, so find the highest block under the roof that
    has air above it (where a player can stand). Lava counts as ground (the lava seas)."""
    secs = {s.get("Y"): s for s in c.get("sections") or []}
    solid = np.zeros((128, 16, 16), dtype=bool)
    ident = np.zeros((128, 16, 16), dtype=np.int16)     # index into names
    names = []
    for sy_ in range(8):
        s = secs.get(sy_)
        if not s:
            continue
        pal, idx = section_names(s)
        if not pal:
            continue
        base = len(names)
        names += pal
        air = np.array([n in AIR for n in pal])
        if idx is None:
            solid[sy_ * 16:sy_ * 16 + 16] = not air[0]
            ident[sy_ * 16:sy_ * 16 + 16] = base
        else:
            idx3 = idx.reshape(16, 16, 16)
            solid[sy_ * 16:sy_ * 16 + 16] = ~air[idx3]
            ident[sy_ * 16:sy_ * 16 + 16] = base + idx3
    standable = solid[:roof - 1] & ~solid[1:roof]          # block at y solid, block above air
    rev = standable[::-1]
    has = rev.any(axis=0)
    top = (roof - 2) - rev.argmax(axis=0)                   # highest y with standable
    sy_arr = np.where(has, top, -1).astype(np.int32)
    bid = np.zeros((16, 16), dtype=np.uint8)
    zz, xx = np.nonzero(has)
    for z, x in zip(zz, xx):
        bid[z, x] = blocks.get(names[ident[top[z, x], z, x]])
    return sy_arr, sy_arr.copy(), bid


def chunk_columns(c, min_y, height, blocks: BlockIds, nether=False):
    """(surface_y, floor_y, block_id) 16x16 arrays for one chunk, or None if not renderable."""
    if not str(c.get("Status", "")).endswith("full"):
        return None
    if nether:
        return nether_columns(c, blocks)
    hm = c.get("Heightmaps") or {}
    surf = hm.get("MOTION_BLOCKING_NO_LEAVES") or hm.get("MOTION_BLOCKING") or hm.get("WORLD_SURFACE")
    if surf is None:
        return None
    bits = max(1, math.ceil(math.log2(height + 1)))
    sy = unpack(surf, bits, 256).reshape(16, 16) + min_y - 1      # [z][x], y of the top block
    fl = hm.get("OCEAN_FLOOR")
    fy = (unpack(fl, bits, 256).reshape(16, 16) + min_y - 1) if fl is not None else sy.copy()
    bid = np.zeros((16, 16), dtype=np.uint8)
    secs = {s.get("Y"): s for s in c.get("sections") or []}
    ys = sy.ravel()
    for sec_y in np.unique(ys >> 4):
        s = secs.get(int(sec_y))
        mask = (ys >> 4) == sec_y
        if not s or "block_states" not in s:
            continue
        bs = s["block_states"]
        pal = [_entry_name(p) for p in bs.get("palette") or []]
        if not pal:
            continue
        cols = np.nonzero(mask)[0]
        if len(pal) == 1 or bs.get("data") is None:
            bid.ravel()[cols] = blocks.get(pal[0])
            continue
        b = max(4, math.ceil(math.log2(len(pal))))
        allidx = unpack(bs["data"], b, 4096)                      # index = (y*16 + z)*16 + x
        local_y = ys[cols] & 15
        z, x = cols // 16, cols % 16
        pi = np.clip(allidx[(local_y * 16 + z) * 16 + x], 0, len(pal) - 1)
        # register only the blocks that are actually on top (a section palette holds far more)
        lut = {int(u): blocks.get(pal[int(u)]) for u in np.unique(pi)}
        bid.ravel()[cols] = np.array([lut[int(v)] for v in pi], dtype=np.uint8)
    return sy, fy, bid


def render_region(path, min_y, height, blocks: BlockIds, nether=False):
    """Arrays for one region: surface y, floor y, block id (512 x 512, [z][x]) and a valid mask."""
    sy = np.zeros((512, 512), dtype=np.int32)
    fy = np.zeros((512, 512), dtype=np.int32)
    bid = np.zeros((512, 512), dtype=np.uint8)
    ok = np.zeros((512, 512), dtype=bool)
    for lx, lz, _ts, c in region.chunks(path):
        cols = chunk_columns(c, min_y, height, blocks, nether)
        if cols is None:
            continue
        z0, x0 = lz * 16, lx * 16
        sy[z0:z0 + 16, x0:x0 + 16], fy[z0:z0 + 16, x0:x0 + 16], bid[z0:z0 + 16, x0:x0 + 16] = cols
        ok[z0:z0 + 16, x0:x0 + 16] = True
    gen = ok.copy()                 # generated chunks
    ok &= sy >= min_y               # minus empty columns (the End's void, Nether columns with no floor)
    return sy, fy, bid, ok, gen


def median3(a):
    """3x3 median (edges repeated): removes single-column spikes such as tree trunks and posts,
    so contours follow the terrain. Only used for drawing; the data tile keeps exact heights."""
    p = np.pad(a, 1, mode="edge")
    stack = np.stack([p[dy:dy + a.shape[0], dx:dx + a.shape[1]] for dy in range(3) for dx in range(3)])
    return np.median(stack, axis=0)


def colorize(sy, fy, bid, ok, blocks: BlockIds, sea=SEA, nether=False):
    """RGBA image array for the topographic map."""
    names = blocks.names
    is_fluid = np.isin(bid, [blocks.ids[n] for n in names if n in FLUIDS])
    water = is_fluid | (sy > fy)
    depth = np.clip(sy - fy, 0, 127)
    land_y = median3(np.where(water, fy, sy).astype(np.float32))
    rgb = _ramp(land_y - sea)
    # block tints (snow, sand, lava ...)
    for n, col in BLOCK_TINT.items():
        if n in blocks.ids:
            m = bid == blocks.ids[n]
            if m.any():
                a = TINT_ALPHA.get(n, 0.4)
                rgb[m] = rgb[m] * (1 - a) + np.array(col, dtype=np.float32) * a
    # hill shading from the terrain gradient (light from the north-west)
    gy, gx = np.gradient(land_y)
    shade = np.clip(1.0 + (-gx - gy) * 0.09, 0.6, 1.35)
    rgb *= shade[..., None]
    # water: blue, darker with depth
    if water.any():
        d = depth[water].astype(np.float32)
        wc = np.stack([40 - d * 0.15, 105 - d * 0.6, 190 - d * 0.7], axis=-1)
        rgb[water] = rgb[water] * 0.12 + np.clip(wc, 10, 255) * 0.88
    # contour lines every 8 blocks of ground height, every 32 stronger
    band = np.floor((land_y - sea) / 8)
    edge = np.zeros_like(ok)
    edge[:, 1:] |= band[:, 1:] != band[:, :-1]
    edge[1:, :] |= band[1:, :] != band[:-1, :]
    major = np.zeros_like(ok)
    b32 = np.floor((land_y - sea) / 32)
    major[:, 1:] |= b32[:, 1:] != b32[:, :-1]
    major[1:, :] |= b32[1:, :] != b32[:-1, :]
    line = edge & ~water
    rgb[line] *= 0.78
    rgb[major & ~water] *= 0.7
    out = np.zeros((512, 512, 4), dtype=np.uint8)
    out[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    out[..., 3] = np.where(ok, 255, 0)
    return out


def data_tile(sy, fy, bid, ok, min_y, gen=None):
    v = np.clip(sy - min_y + 1, 0, 511)
    depth = np.clip(sy - fy, 0, 127)
    out = np.zeros((512, 512, 4), dtype=np.uint8)
    out[..., 0] = ((depth << 1) | (v >> 8)).astype(np.uint8)
    out[..., 1] = (v & 255).astype(np.uint8)
    out[..., 2] = bid
    out[..., 3] = 255
    out[~ok] = (0, 0, 0, 255)          # v = 0 means "no data"
    if gen is not None:
        out[gen & ~ok] = (0, 0, 255, 255)  # generated but empty (void / no floor): v = 0, B = 255
    return out


def _render_one(args):
    """Worker: render one region file into its four output files. Returns (name, rx, rz, drawn)."""
    f, out_dir, min_y, height, nether = args
    f, out_dir = pathlib.Path(f), pathlib.Path(out_dir)
    rx, rz = region.region_coords(f)
    blocks = BlockIds()            # per region: one byte of block id is plenty for 512 x 512 columns
    sy, fy, bid, ok, gen = render_region(f, min_y, height, blocks, nether)
    if not gen.any():
        return f.name, rx, rz, False
    img = colorize(sy, fy, bid, ok, blocks, sea=sea_level(min_y, nether), nether=nether)
    Image.fromarray(img, "RGBA").save(out_dir / f"r.{rx}.{rz}.png", optimize=True)
    Image.fromarray(img, "RGBA").resize((128, 128), Image.LANCZOS).save(out_dir / f"r.{rx}.{rz}.q.png", optimize=True)
    Image.fromarray(data_tile(sy, fy, bid, ok, min_y, gen), "RGBA").save(out_dir / f"r.{rx}.{rz}.d.png", optimize=True)
    (out_dir / f"r.{rx}.{rz}.json").write_text(json.dumps(blocks.names, separators=(",", ":")))
    return f.name, rx, rz, True


def sea_level(min_y, nether):
    return 32 if nether else SEA if min_y < 0 else 50


def render_dimension(region_dir, out_dir, *, label, min_y=-64, height=384, spawn=None, force=False, log=print, workers=None):
    """Render changed regions in parallel (WORKERS env, default: CPUs available to the process)."""
    import concurrent.futures
    import os
    region_dir, out_dir = pathlib.Path(region_dir), pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_f = out_dir / "cache.json"
    cache = json.loads(cache_f.read_text()) if cache_f.exists() and not force else {}
    meta_f = out_dir / "meta.json"
    nether = "nether" in label.lower()
    regions, todo, stamps, t0 = [], [], {}, time.time()
    for f in sorted(region_dir.glob("r.*.*.mca")):
        st = f.stat()
        if st.st_size < 8192:
            continue
        rx, rz = region.region_coords(f)
        stamps[f.name] = [st.st_size, int(st.st_mtime)]
        if cache.get(f.name) == stamps[f.name] and (out_dir / f"r.{rx}.{rz}.png").exists():
            regions.append([rx, rz])
        else:
            todo.append(f)
    if not workers:                 # a Docker CPU quota does not show in the CPU count: set WORKERS there
        workers = int(os.environ.get("WORKERS", 0)) or min(4, os.cpu_count() or 1)
    workers = max(1, min(workers, len(todo) or 1, 61))
    done = 0
    with concurrent.futures.ProcessPoolExecutor(max_workers=max(1, workers)) as ex:
        for name, rx, rz, drawn in ex.map(_render_one, [(str(f), str(out_dir), min_y, height, nether) for f in todo]):
            cache[name] = stamps[name]
            if drawn:
                regions.append([rx, rz])
            done += 1
            if done % 10 == 0:          # keep progress if the run is interrupted
                cache_f.write_text(json.dumps(cache))
    meta = {"label": label, "min_y": min_y, "height": height, "sea": sea_level(min_y, nether), "regions": sorted(regions),
            "spawn": spawn, "rendered": time.strftime("%Y-%m-%d %H:%M"), "contours": [8, 32]}
    meta_f.write_text(json.dumps(meta, separators=(",", ":")))
    cache_f.write_text(json.dumps(cache))
    log(f"{label}: {len(regions)} regions, {done} re-rendered in {time.time() - t0:.1f}s with {workers} workers", flush=True)
    return meta
