# mc-mapper

Reads Minecraft Java world files directly (no server plugin, no game client) and renders a
**topographic map** of each dimension, with **x / y / z and the block under the mouse** in a
small self-contained web viewer. Built for the Taylor House game admin panel
(`https://gameadmin.weareninjas.org/maps/`), but the viewer works from any static file server.

## What it draws

Two styles, switchable in the viewer:

- **Terrain** (default): the colour of the top block (leaves, snow and plants included, like an
  in-game map), averaged from the game's own textures; grass, leaves and water tinted by the
  biome as in game; relief shading like an in-game map; faint contours every 16 blocks.
- **Elevation**: the topographic view below.

Mouse-over shows x / y / z, the block, water depth and the **biome**.

### Elevation style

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
python devserver.py 8766 public=path/to/world   # http://127.0.0.1:8766/ (viewer + out/ as data/, Refresh works)
pip install playwright && python tests/browser_check.py   # drives Edge: readout vs. region data
python tests/refresh_check.py http://127.0.0.1:8766/      # Redraw all, progress bar, history
```

## Refresh, progress and history

Each run writes `out/status.json` (state, regions done / total, current region, elapsed, ETA;
updated every 2 s) and appends to `out/history.json` (last 60 runs: trigger nightly / manual /
startup, forced or not, seconds per world and dimension). The viewer shows a progress bar
while a run is going, a History panel (typical refresh time, last full redraw) and, when the
host sets `data-url` on `#refreshctl`, **Refresh** (changed regions) and **Redraw all** buttons.
gameadmin's `POST /api/maps/refresh {"mode": "changed"|"all"}` writes `/out/refresh.request`
in the container; `run.sh` checks for it every 10 s, so runs never overlap.

## Deploy (docker-personal)

`compose.yaml` builds `homelab/mcmap` and re-renders the three worlds every night at 03:15
(`RUN_AT`; changed regions only), read-only mounts, 2 CPUs, low priority. Manual run:
`docker compose exec mcmap sh -c 'python -m mcmap /out $WORLDS'` (`--force` redraws everything). gameadmin serves `viewer/` at `/maps/` and `out/` at
`/maps/data/` straight from `/data/stacks/mcmap` (it already mounts `/data/stacks` read-only).

## Block colours

`mcmap/colors.json` (block -> average top-face colour + biome tint kind) and `mcmap/biomes.json`
(biome -> grass / foliage / water colours) are generated from the Minecraft client jar; only these
numbers are kept, no textures. Regenerate after a Minecraft update that adds blocks or biomes:

```sh
# client jar URL: https://piston-meta.mojang.com/mc/game/version_manifest_v2.json -> version -> downloads.client
python tools/extract_colors.py client.jar
```

26.x notes: palette entries with block states are `{"id", "properties"}` (older: `{"Name",
"Properties"}`); biomes keep colours in `effects` (`water_color`, `grass_color`,
`foliage_color`, `dry_foliage_color`, `grass_color_modifier`).

## Look

The viewer uses the homelab's shared design system: `viewer/ui.css` is a byte-identical copy of
gameadmin's `static/ui.css` (Homelab repo, `docs/design.md`); re-copy it when that changes.
Inside gameadmin the `<!--NAV-->` marker becomes `<script src="/ui.js">`, which adds the panel's
icon rail; standalone (devserver) the page has no rail.

## Pre-render hook

`PRE_RENDER_HOOK` (compose.yaml) is run by `run.sh` before each scheduled render; its failure never
stops the render. On docker-personal it snapshots `out/` into the Homelab archive
(`/data/stacks/archive`, see the Homelab repo `hosts/docker-personal/archive/`), so past maps can be
browsed from the game admin Archive page.
