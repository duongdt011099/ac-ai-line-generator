# CLAUDE.md

Guidance for Claude Code when working in this repository.

## What this is

AC AI Line Generator builds Assetto Corsa AI files from a track's 3D model (`.kn5`):
`ai/fast_lane.ai`, `ai/pit_lane.ai`, `data/side_l.csv`, `data/side_r.csv`, `data/ai_hints.ini`.
It has a Tk desktop app (`ac_ailine/gui.py`) and a CLI (`ac_ailine/generate.py`). **Add pit boxes…** opens a pit box editor that adds `AC_PIT_n` / `AC_START_n` dummies in an extra kn5. It runs on Windows, and the
user's game is at `D:\steam\steamapps\common\assettocorsa\content\tracks`.

## Running

- Use the `py` launcher (`py -m ac_ailine.gui`, `py -m ac_ailine.generate <track> [--layout L]`). The plain
  `python` on this machine lacks scipy.
- Run `-m` from the repo root without `-I` (with `-I` the package isn't found).
- Dependencies: numpy, scipy, matplotlib, pillow (`requirements.txt`).
- Synthetic test tracks: `py tests/make_synthetic_track.py synthetic`, then run the generator on them.

## Layout

| file | role |
|---|---|
| `generate.py` | CLI, `build()` pipeline, `save_outputs`, `install_ai`, preview drawing (`draw_preview`, `ZoomImage`) |
| `gui.py` | main window `App`, `InstallDialog`, `JunctionDialog`, `Tooltip` + `TIPS` texts |
| `theme.py` | dark ttk theme (palette constants, `apply`, `dark_titlebar`, `style_text`) |
| `viewer.py` | `MapViewer`: fast zoom/pan (pre-rendered image cropped while moving, sharp render after) |
| `kn5.py`, `track.py` | read models, rasterise drivable surface into `SurfaceGrid` |
| `trackmap.py` | follow the track's `map.png`/`map.ini` (`map_route`, `bridge_off_road` for stale maps, `map_overlay`, `loop_through_mask`) |
| `centerline.py` | road-tracing walk when no usable map |
| `junctions.py` | road-split detection, map-based decisions, junction drawings |
| `racing_line.py` | min-curvature + grip-weighted optimisation, speed profile |
| `pit.py` | `pit_lane.ai` (parallel-offset lane, wall clearance; road-following fallback) |
| `pitboxes.py` | add pit boxes / grid spots: `load_scene`, `pit_row` / `grid_row` (continue the track's pattern), `Row.parallel_poses` + `parallel_valid` (second row beside the track's boxes), `save_scene` (dummy-only `ac_ailine_pits.kn5` + `models.ini` + `ui_track.json`; moved own boxes patched in place in the track's kn5, `patch_own`) |
| `piteditor.py` | `PitEditor` window (map with `map.png` and boxes drawn as canvas items over `MapViewer`; every box draggable / turnable, Ctrl+click multi-select) |
| `hints.py` | `ai_hints.ini` (rare, mild BRAKEHINT / HINT / one-sided DANGER) |
| `aifile.py` | `.ai` format read/write (18-float payload, lookup grid), side CSVs |
| `assets/` | `icon.ico`/`icon.png` (drawn by `make_icon.py`); `make_banner.py` draws `docs/banner.png` |

## Conventions

- The track's `map.png` is always used when it lines up with the road; there is no option to turn it off.
- UI colours come from `theme.py` constants (`T.FG`, `T.MUTED`, `T.ACCENT`, …). Don't hard-code hex colours in
  `gui.py`. The zoomable maps are dark (`MAP_BG`); the saved `preview.png`/`junctions.png` stay light.
- Every option in the window has a tooltip in `TIPS`. Add one for any new option.
- Speeds account for crests (`vertical_curvature`), and the line keeps `--wall-clearance` from walls at the edge (`wall_distances` in `hints.py`).
- `ai_hints.ini` entries should be rare and mild: too many hints make the AI slow (tested on Le Mans).
- Keep README.md in sync: the beginner tutorial at the top, technical details under "For advanced users".
  Screenshots live in `docs/screenshots/` (window at 1600x985, default options, title bar included, no temp paths in the log);
  rerun `make_banner.py` after retaking `2-preview.png`.
- Copyright: © 2026 duongdt011099 (MIT, see `LICENSE`).

## Testing safely

- Never write into the user's game folder while testing. Use a fake track folder or output in a scratch directory,
  and patch `App._save` so `~/.ac_ailine_gui.json` isn't changed.
- Check UI changes with screenshots (PIL `ImageGrab` of the Tk window, `attributes('-topmost', True)` first).
- Don't commit `ai_out/` or other generated output (see `.gitignore`).
