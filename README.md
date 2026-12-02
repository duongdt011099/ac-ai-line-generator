# AC AI-Line Generator

Builds an Assetto Corsa `fast_lane.ai` automatically from the track's own 3D model. You don't need to drive a lap.

## How it works

1. **Reads the track model.** It parses every `.kn5` in the track folder (or the files listed in `models_<layout>.ini`) and keeps only the physics meshes whose surface is drivable. Those are the meshes named `1ROAD…`, `1KERB…`, and any other key marked `IS_VALID_TRACK=1` in `data/surfaces.ini`. Grass, sand, walls and scenery are ignored.
   A mesh counts as the longest surface key it matches, so `01ASPHB` (run-off) is not confused with `01ASPH`. Surfaces flagged `IS_PITLANE=1` are excluded.
2. **Maps the drivable surface.** The road triangles are rasterised to a 0.3 m grid. Each cell stores the lowest and highest road height, so bridges and crossovers are treated as separate layers.
3. **Finds the route from the track's own map.** AC draws `map.png` from the track's original AI line, so it shows which way the lap goes. The tool traces it from the start grid (`data/map.ini` converts pixels to world positions; without it, the picture is lined up with the road automatically). The route must close into a lap and run on the road, otherwise it is not used. With a map, there are no road-split questions: no service roads, old banking or alternative layouts.
   The map's line also decides which part of a wide paved area is the track. Some tracks (Le Mans, for example) use the same asphalt for the circuit and for big run-off areas, other layouts' roads or service roads next to it. Where the paved area is much wider than the road nearby, only a band of the usual width around the map's line counts as track.
   **Racing surface:** many tracks mark aprons, run-off, gravel or service roads as valid in `surfaces.ini`. The racing line only uses the surfaces the route actually runs on, plus kerbs (`--all-surfaces` turns this off). A kerb marks the edge of the track: the track ends `--kerb-width` metres (default 0.5) onto the first kerb, even where the same asphalt continues behind it as run-off (common at chicanes, e.g. Le Mans). With the default `--margin` the AI's wheels just touch the kerbs instead of riding over them. Raised objects at the track edge (a surface that steps up more than 7 cm, such as a sausage kerb) are cut out of the track, with 0.4 m clearance around them. Narrow gaps such as drains or grilles across the track are filled in.
   **Without a usable map**, it traces the road surface instead: It starts at `AC_START_0`, using the grid slots to work out the driving direction. From there it walks forward, casting rays left and right to find both track edges, and stops when the loop closes. Widths that suddenly jump, for example at a pit entry, exit or run-off, are clamped. This keeps the pit lane from being treated as racing surface.
   **Road splits:** if the road divides around an island (two drivable routes, e.g. an alternative layout, a bypass or an access road), the tool works out both routes and saves `junctions.png`. It opens the picture and asks in the console which way to go at each split: **A** (orange, solid) or **B** (blue, dashed). Your answers are printed as a code such as `--choices BAA` so you can re-run without being asked again.
   If the track has a `map.png` that lines up with the road (even one that could not be traced into a full lap), it decides the splits itself: the branch that runs on the map's line (80 % or more of it) is the track, and the other one (a service road, run-off or another layout's road) is dropped without asking. If both branches are on the map, A is kept. You are only asked about splits the map does not cover, and those are shown with the map drawn in green under both routes. `--choices` still overrides the map.
4. **Optimises the racing line.** Every centreline node can slide sideways inside the track, keeping `--margin` metres from each edge.
   First it finds the minimum-curvature line (∫κ² ds, L-BFGS-B with an analytic gradient). That line is smooth, but it treats turning on the approach to a corner as just as costly as turning at the apex, so it often stays near mid-track before a corner instead of swinging out to the far edge.
   It then runs grip-weighted passes. Curvature is weighted by how much lateral grip the car is using at that point (from the speed estimate), so turning mid-corner is expensive and moving across the track on the approach or exit is almost free. The result is the real-world line: out to the far edge before the corner, clip the apex, run out to the edge on exit. The pass with the best estimated lap is kept (on Spa, about 2 s faster than plain minimum curvature).
   It also keeps lane changes out of braking zones: the line moves to the outside before the braking point instead of crossing the track while the car brakes hard, which makes AI cars lock up or run wide. The speed estimate brakes mostly in a straight line too, so the target speeds and brake points written into the line don't ask the AI to trail-brake at the limit.
5. **Writes `fast_lane.ai`.** Points are spaced 1 m apart, and their heights come from the road surface. Point 0 is placed on the start/finish line (`AC_TIME_0_L/R`).
   The file is written in AC's full format: the points, an 18-value payload per point (target speed, gas/brake, corner radius, distance to the left/right track edge, road normal, direction, grade) and the spatial lookup grid AC uses to find the nearest point. AC does not rebuild these from a points-only file, so all of it is computed here.
6. **Writes the track edges, `side_l.csv` and `side_r.csv`.** One row per `fast_lane.ai` point: the left/right track edge next to that point (`x, y, -z`, as AC stores them) and the distance along the edge (0 to 1). These go in the layout's `data` folder.
7. **Builds the pit lane, `pit_lane.ai`.** It uses the pit lane surface (meshes whose key has `IS_PITLANE=1` in `surfaces.ini`) and the pit boxes (`AC_PIT_n`):
   * the two far ends of the pit surface are the entry and exit, and the line runs along the track side of the pit surface (the driving lane; boxes are on the other side);
   * when the pits run alongside the track (most circuits), the pit lane is a smooth sideways move away from the racing line: it eases out over `--pit-lead` metres (default 200), holds the lane past the boxes and eases back in, with no steps where the pit surface changes width. It keeps at least 2.5 m from walls (`WALL` meshes), such as the pit wall and its ends;
   * otherwise (a separate pit entry or exit road), it joins the racing line `--pit-lead` metres before the entry and after the exit, following the actual entry/exit roads;
   * speeds are capped at `--pit-speed` (default 70 km/h). Like AC's own pit lines, it has no lookup grid.
   If the track has no pit lane surface, `pit_lane.ai` is skipped and the log says so.
8. **Writes AI hints, `ai_hints.ini`** (in `data`). AC applies these per-section tweaks on top of the line:
   AC's AI already brakes and corners from the line itself, so hints are only written where it tends to get it wrong, and they are mild. A `HINT` value multiplies the corner radius the AI sees, so values below 1 make it lift and change down; too many of them make it slow in fast corners.
   * `BRAKEHINT` (0.95, or 0.92 on steeper slopes) only for big stops (80+ km/h) that are clearly downhill (2 % or more), where the car needs longer to stop than the AI expects;
   * `HINT` (0.95, or 0.92 for big crests) only for corners taken near the grip limit over a real crest, where the car goes at least 0.3 g light while turning hard;
   * `DANGER` (0.4-0.8, one side) where a wall (surface key containing `WALL`) is within 1.5 m of the outside of a fast corner, on the way out (off the brakes), where running wide hits it. Walls along straights and in braking zones are not flagged: on circuits lined with barriers (Le Mans, street tracks) that would make the AI cautious, and slow, into every corner.
   Each section has a comment saying why it is there, so the values are easy to tune by hand.

## Install

Python 3.9+ with `numpy`, `scipy` and `matplotlib`:

```
pip install numpy scipy matplotlib pillow
```

## Use (window)

Double-click **`Start GUI.bat`** (or `AC AI Line Generator.pyw`).

1. **Track**: the AC tracks folder is found from Steam automatically; otherwise press *Browse…*. Pick the track and layout from the lists.
2. **Options**: distance from the track edge, kerbs, reverse direction. The defaults are fine for most tracks.
3. Press **Generate**. Progress is shown on the *Log* tab; when it finishes the *Preview* tab shows the line. The preview fills the tab and is zoomable: scroll the mouse wheel to zoom in where the cursor is, drag to move around, and double-click or press **Fit** to see the whole track again. While you move it shows a quick picture; a moment after you stop, the visible area is redrawn at full detail. If the road splits somewhere, a window shows the whole track with every split circled in red and asks A or B for each. The list of splits scrolls sideways (scrollbar or mouse wheel) when there are many; press a split's **Show** button (or its name) to zoom the map to it, and **Whole track** to see everything again. The map zooms and drags like the Preview tab.
4. If the preview looks right (the pit lane is the dashed magenta line), press **Install into AC…**. A window lists the files (`ai\fast_lane.ai`, `ai\pit_lane.ai`, `data\side_l.csv`, `data\side_r.csv`, `data\ai_hints.ini`), what each one is, and whether it is new or replaces a current file (with that file's date). Untick any file you don't want to install. **Keep a backup** (on by default) leaves each replaced file next to the new one as `<name>.bak-<date>`. Press **Install** (or **Cancel**); afterwards the window lists what was installed and where the backups are.

Rest the mouse on any option in the window to see what it does. The window uses a dark theme (dark title bar on Windows 10/11), and the preview and road-split maps are drawn dark to match.

Output goes to `ai_out\<track>_<layout>\`. Your choices are remembered for next time.

## Use (command line)

```
# generate into ./ai_out (fast_lane.ai, pit_lane.ai, side_l.csv, side_r.csv, racing_line.csv, preview.png)
python -m ac_ailine.generate "C:\Program Files (x86)\Steam\steamapps\common\assettocorsa\content\tracks\mytrack"

# track with layouts
python -m ac_ailine.generate "...\tracks\mytrack" --layout gp

# write straight into the track (ai\fast_lane.ai, ai\pit_lane.ai, data\side_l.csv, data\side_r.csv; old files are backed up first)
python -m ac_ailine.generate "...\tracks\mytrack" --layout gp --install

# look inside any .ai file
python -m ac_ailine.generate --inspect "...\mytrack\ai\fast_lane.ai"
```

After installing, start a practice session with AI on that track.

Always open `preview.png` before installing. It shows the detected track edges, the racing line coloured by an estimated speed, and the start point with an arrow for the driving direction.

## Useful options

| option | meaning |
|---|---|
| `--margin 1.2` | metres from the car's centre to each edge (about half a car width). Lower it (e.g. `0.9`) to use more of the track and the kerbs. Raise it if AI cars clip walls. |
| `--no-hints` | don't generate `ai_hints.ini` |
| `--no-backup` | with `--install`: overwrite the track's files without keeping `.bak` copies |
| `--no-pit` | don't generate `pit_lane.ai` |
| `--pit-speed 70` | pit lane speed in km/h |
| `--pit-lead 200` | metres of track before the pit entry and after the exit included in `pit_lane.ai` |
| `--refine-passes 5` | grip-weighted passes that pull the line wide before and after corners. `0` gives the plain minimum-curvature line. |
| `--no-kerbs` | don't treat kerbs as usable track |
| `--kerb-width 0.5` | how far onto a kerb the track counts (m; *How far onto kerbs* in the window). Raise it (e.g. 1.0-1.5) to let the line use more kerb on tracks with flat kerbs; `0` keeps the wheels off the kerbs. |
| `--reverse` | drive the other way (reverse layouts) |
| `--start x,y,z --dir dx,dz` | manual start position and direction when the track has no `AC_START_0` |
| `--seed-ai file.ai` | take the start point and direction from any existing line, even a bad one |
| `--choices BAA` | answers for the road-split questions, in order (A = orange/auto, B = blue/other branch) |
| `--all-surfaces` | race on every surface marked valid in `surfaces.ini` |
| `--no-junctions` | don't look for road splits |
| `--follow file.ai` | use an existing line, even a rough one (or one from another layout), as the path instead of auto-walking. Use it where the road splits into two branches, so the line takes the right one. |
| `--mesh-regex "^1ASPH"` | add extra drivable mesh names if the track uses non-standard naming |
| `--cell 0.3` | grid resolution. Use 0.5 for very large tracks to save RAM. |
| `--mu/--accel/--brake/--vmax` | grip and car limits for the target speeds written into the line (and shown in the preview/CSV) |

## Limitations

* Encrypted or protected `.kn5` files (some paid mods) can't be read.
* Point-to-point tracks (hillclimbs) work: the walk stops where the road ends.
* The pit lane needs a pit lane surface (`IS_PITLANE=1`). If the pit entry or exit can't be reached over drivable surface, that end is joined to the racing line with a smooth curve instead. Check the dashed line in the preview.
* The line is minimum-curvature, which is a very good approximation of the fastest line. It is not a full lap-time optimisation with car physics, so it doesn't model late braking points per car.
* Road splits are found as islands enclosed by drivable road. A split whose branches only touch at a single point, with no enclosed island, isn't detected. Check the preview, and if needed use `--follow`.
* Junction handling is heuristic. Where a pit lane or run-off merges into the track over a very long distance, check the preview and raise `--margin` or use `--no-kerbs` if needed.

## Tests

`python tests/make_synthetic_track.py synthetic` builds two test tracks:

* a GP-style circuit with a hairpin, esses, chicane, kerbs, grass and a pit lane
* a figure-eight with a bridge

Running the generator on both checks the full pipeline.

## Copyright

© 2026 [duongdt011099](https://github.com/duongdt011099). The window shows this at the bottom left, with a link to the GitHub page.
