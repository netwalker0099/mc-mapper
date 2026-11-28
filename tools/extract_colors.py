#!/usr/bin/env python3
"""Build mcmap/colors.json and mcmap/biomes.json from a Minecraft client jar.

Only derived numbers leave the jar (an average colour per block, colours per biome); no textures
are copied. Run it when Minecraft adds blocks or biomes:

    python tools/extract_colors.py client.jar        (download: see README, "Block colours")

Block colour = average of the texture on the block's top face (alpha-weighted, first animation
frame), found through blockstates -> model -> parent models -> texture references, so stairs and
slabs take their material's colour. Blocks the game tints by biome are marked:
1 grass, 2 foliage, 3 water, 4 dry foliage. Biome colours follow the game: explicit colours in
the biome's effects, otherwise the grass/foliage colour maps at (temperature, downfall), with the
swamp and dark-forest grass modifiers.
"""
import io
import json
import pathlib
import sys
import zipfile

from PIL import Image

OUT = pathlib.Path(__file__).resolve().parents[1] / "mcmap"
TOP_KEYS = ("top", "up", "end", "all", "texture", "cross", "plant", "crop", "flower", "pattern", "wool",
            "side", "front", "particle")
GRASS = {"grass_block", "short_grass", "tall_grass", "fern", "large_fern", "sugar_cane", "potted_fern", "bush"}
FOLIAGE = {"oak_leaves", "jungle_leaves", "acacia_leaves", "dark_oak_leaves", "mangrove_leaves", "vine"}
FIXED = {"birch_leaves": (128, 167, 85), "spruce_leaves": (97, 153, 97), "lily_pad": (32, 128, 48),
         "redstone_wire": (175, 20, 10), "attached_melon_stem": (90, 150, 30), "attached_pumpkin_stem": (90, 150, 30),
         "melon_stem": (90, 150, 30), "pumpkin_stem": (90, 150, 30)}
DRY = {"leaf_litter"}
WATER = {"water", "bubble_column"}
OVERRIDE = {"water": (255, 255, 255), "lava": (207, 92, 20), "air": (0, 0, 0), "cave_air": (0, 0, 0), "void_air": (0, 0, 0)}


def rgb_hex(s):
    s = s.lstrip("#")
    return [int(s[i:i + 2], 16) for i in (0, 2, 4)]


class Jar:
    def __init__(self, path):
        self.z = zipfile.ZipFile(path)
        self.names = set(self.z.namelist())
        self._models = {}

    def json(self, name):
        return json.loads(self.z.read(name))

    def model(self, ref):
        """Model with its parents' textures merged in (child wins)."""
        ref = ref.replace("minecraft:", "")
        if ref in self._models:
            return self._models[ref]
        path = f"assets/minecraft/models/{ref}.json"
        if path not in self.names:
            self._models[ref] = {}
            return {}
        m = self.json(path)
        tex = {}
        if m.get("parent") and not m["parent"].startswith("builtin/"):
            tex.update(self.model(m["parent"]).get("textures", {}))
        tex.update(m.get("textures") or {})
        res = {"textures": tex}
        self._models[ref] = res
        return res

    def texture_color(self, ref):
        ref = ref.replace("minecraft:", "")
        path = f"assets/minecraft/textures/{ref}.png"
        if path not in self.names:
            return None
        im = Image.open(io.BytesIO(self.z.read(path))).convert("RGBA")
        w, h = im.size
        if h > w:                                   # animated: first frame
            im = im.crop((0, 0, w, w))
        px = list(im.get_flattened_data()) if hasattr(im, "get_flattened_data") else list(im.getdata())
        tot = sum(p[3] for p in px)
        if tot == 0:
            return None
        return [round(sum(p[c] * p[3] for p in px) / tot) for c in range(3)], tot / (255 * len(px))


def first_model(bs):
    if "variants" in bs:
        v = next(iter(bs["variants"].values()))
        return (v[0] if isinstance(v, list) else v).get("model")
    for part in bs.get("multipart") or []:
        a = part.get("apply")
        a = a[0] if isinstance(a, list) else a
        if a and a.get("model"):
            return a["model"]
    return None


def resolve(tex, key, depth=0):
    v = tex.get(key)
    while isinstance(v, str) and v.startswith("#") and depth < 10:
        v = tex.get(v[1:])
        depth += 1
    return v


def blocks(jar: Jar):
    out = {}
    for name in sorted(n for n in jar.names if n.startswith("assets/minecraft/blockstates/") and n.endswith(".json")):
        block = name.rsplit("/", 1)[1][:-5]
        if block in OVERRIDE:
            out[block] = list(OVERRIDE[block]) + [3 if block in WATER else 0]
            continue
        model = first_model(jar.json(name))
        if not model:
            continue
        m = jar.model(model)
        tex = m.get("textures", {})
        col = None
        for k in TOP_KEYS:
            ref = resolve(tex, k)
            if isinstance(ref, str) and (c := jar.texture_color(ref)):
                col = c[0]
                break
        if col is None:
            continue
        tint = 1 if block in GRASS else 2 if block in FOLIAGE else 3 if block in WATER else 4 if block in DRY else 0
        if block in FIXED:
            col = list(FIXED[block])
            tint = 0
        out[block] = col + [tint]
    return out


def colormap(jar, name):
    return Image.open(io.BytesIO(jar.z.read(f"assets/minecraft/textures/colormap/{name}.png"))).convert("RGB")


def biomes(jar: Jar):
    grass, foliage, dry = colormap(jar, "grass"), colormap(jar, "foliage"), colormap(jar, "dry_foliage")
    out = {}
    for name in sorted(n for n in jar.names if n.startswith("data/minecraft/worldgen/biome/") and n.endswith(".json")):
        b = jar.json(name)
        key = name.rsplit("/", 1)[1][:-5]
        t = max(0.0, min(1.0, float(b.get("temperature", 0.5))))
        d = max(0.0, min(1.0, float(b.get("downfall", 0.5)))) * t
        xy = (int((1 - t) * 255), int((1 - d) * 255))
        e = b.get("effects") or {}
        g = rgb_hex(e["grass_color"]) if "grass_color" in e else list(grass.getpixel(xy))
        mod = e.get("grass_color_modifier")
        if mod == "swamp":
            g = [106, 112, 57]                       # the game picks #4C763C / #6A7039 by noise; use the common one
        elif mod == "dark_forest":
            g = [((c & 0xFE) + v) >> 1 for c, v in zip(g, (0x28, 0x34, 0x0A))]
        f = rgb_hex(e["foliage_color"]) if "foliage_color" in e else list(foliage.getpixel(xy))
        df = rgb_hex(e["dry_foliage_color"]) if "dry_foliage_color" in e else list(dry.getpixel(xy))
        w = rgb_hex(e.get("water_color", "#3f76e4"))
        out[key] = {"grass": g, "foliage": f, "dry": df, "water": w}
    return out


def main(argv):
    if not argv:
        sys.exit(__doc__)
    jar = Jar(argv[0])
    b, bi = blocks(jar), biomes(jar)
    (OUT / "colors.json").write_text(json.dumps(b, separators=(",", ":"), sort_keys=True))
    (OUT / "biomes.json").write_text(json.dumps(bi, separators=(",", ":"), sort_keys=True))
    print(f"{len(b)} block colours, {len(bi)} biomes -> {OUT}")


if __name__ == "__main__":
    main(sys.argv[1:])
