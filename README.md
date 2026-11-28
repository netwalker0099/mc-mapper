# mc-mapper

Reads Minecraft Java world files directly (no server plugin, no game client) and renders a
**topographic map** of each dimension, with **x / y / z and the block under the mouse** in a
small self-contained web viewer. Built for the Taylor House game admin panel
(`https://gameadmin.weareninjas.org/maps/`), but the viewer works from any static file server.

## What it draws

- **Elevation colours** (green lowlands → tan → brown → grey → snow-white peaks), relative to
  sea level, with **hill shading**.
- **Contour lines** every 8 blocks, darker every 32 (drawn from a 3x3-median of the ground, so
  tree trunks and posts don't wobble them; mouse-over uses exact heights).
- **Water** in blue, darker with depth; **lava** orange; snow, ice, sand and a few others tinted.
- **Nether**: the floor a player can stand on under the bedrock roof. **End**: the islands;
  void stays transparent. Chunks that were never generated are left empty.
- Viewer: pan (drag), zoom (wheel / buttons, around the cursor), world + dimension picker,
  chunk/region grid, spawn marker, click to copy `/tp @s x y z`, view kept in the URL.

## How it works

`mcmap/` (Python, numpy + Pillow):
- `nbt.py`, `region.py`: Anvil `.mca` region files and NBT, including the 26.x layout
  (`dimensions/minecraft/<dim>/region`) and the newer mixed-list encoding of block palettes.
- `render.py`: per chunk, surface height from the heightmaps (`MOTION_BLOCKING_NO_LEAVES`,
  `OCEAN_FLOOR`), top block from the section palette; per region (512 x 512 blocks) it writes
  `r.X.Z.png` (map), `r.X.Z.q.png` (1/4 size for zoomed-out views), `r.X.Z.d.png` (data tile:
  height, water depth, block index) and `r.X.Z.json` (that region's block names). Unchanged
  region files are skipped (`cache.json`).
- `__main__.py`: `python -m mcmap OUT name=/path/to/world ...` renders every dimension and
  writes `OUT/index.json`.

`viewer/`: `index.html`, `map.js`, `map.css`, no libraries or CDN (works under a strict CSP).
It expects the render output at `data/` relative to the page.

Speed: about 1.5-2.5 s per region on one core, so a 536-region world takes ~15-20 minutes the
first time and seconds afterwards.

## Run locally

```sh
pip install numpy pillow
python -m mcmap out public=path/to/world        # render
python devserver.py                              # http://127.0.0.1:8766/ (viewer + out/ as data/)
pip install playwright && python tests/browser_check.py   # drives Edge: readout vs. region data
```

## Deploy (docker-personal)

`compose.yaml` builds `homelab/mcmap` and re-renders the three worlds every 30 minutes,
read-only mounts, 2 CPUs, low priority. gameadmin serves `viewer/` at `/maps/` and `out/` at
`/maps/data/` straight from `/data/stacks/mcmap` (it already mounts `/data/stacks` read-only).
