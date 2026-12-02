<p align="center">
  <img src="docs/banner.png" alt="AC AI Line Generator" width="100%">
</p>

<p align="center">
  <a href="#quick-start-no-programming-needed"><b>Quick start</b></a> ·
  <a href="#making-an-ai-line-step-by-step"><b>Tutorial</b></a> ·
  <a href="#troubleshooting"><b>Troubleshooting</b></a> ·
  <a href="#for-advanced-users"><b>Advanced</b></a>
</p>

<p align="center">
  <img alt="Windows" src="https://img.shields.io/badge/Windows-10%20%7C%2011-1b212d?style=flat-square&logo=windows&logoColor=white">
  <img alt="Python 3.9+" src="https://img.shields.io/badge/Python-3.9%2B-1b212d?style=flat-square&logo=python&logoColor=white">
  <img alt="Assetto Corsa" src="https://img.shields.io/badge/Assetto%20Corsa-tracks-ef5a3c?style=flat-square">
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/License-MIT-4fd08c?style=flat-square"></a>
</p>

Makes the AI files for any **Assetto Corsa** track, built from the track's own 3D model, without driving a lap. That includes mods that came without AI or with a bad AI line. You see the result before anything is installed into the game.

| | Output | File and purpose |
|---|---|---|
| 🏁 | **Racing line** | `ai/fast_lane.ai`: the line and target speeds the AI cars drive |
| 🔧 | **Pit lane** | `ai/pit_lane.ai`: in and out of the pits, clear of the walls |
| 🧱 | **Track edges** | `data/side_l.csv`, `data/side_r.csv`: keeps the AI on the road |
| 🧠 | **AI hints** | `data/ai_hints.ini`: earlier braking for big stops, care over crests |

<p align="center">
  <img src="docs/screenshots/2-preview.png" alt="The app after generating an AI line for Portimão" width="100%">
  <br><sub>A generated line for Portimão: red = racing line, magenta dashes = pit lane, green dot = start.</sub>
</p>

---

## Quick start (no programming needed)

You need Windows, Assetto Corsa and about 10 minutes for the first-time setup.

### Step 1: Install Python (one time only)

The generator is written in Python, a free program that has to be installed once.

1. Go to **https://www.python.org/downloads/** and press the yellow **Download Python** button.
2. Run the downloaded file.
3. ⚠️ **On the first screen, tick "Add python.exe to PATH"** at the bottom, then press **Install Now**.
4. When it says *Setup was successful*, close it.

> Already have Python 3.9 or newer? Skip this step.

### Step 2: Download the generator

1. On this page, press the green **Code** button, then **Download ZIP**.
2. Right-click the downloaded ZIP and choose **Extract All…**. Put the folder anywhere you like, for example `Documents\AC AI Line Generator`.

### Step 3: Install the add-ons (one time only)

Open the extracted folder and double-click **`Install.bat`**. A black window downloads the parts the generator needs (numpy, scipy, matplotlib, pillow). When it says **Done**, press any key to close it.

> If it says *Python is not recognised*, Python was installed without "Add python.exe to PATH". Run the Python installer again, choose **Modify**, and tick that option.

### Step 4: Open the app

Double-click **`Start GUI.bat`**. The window opens full screen.

![Main window](docs/screenshots/1-main-window.png)

---

## Making an AI line, step by step

### 1. Pick the track

* **AC tracks folder** is found automatically from Steam. If it is empty, press **Browse…** and choose `assettocorsa\content\tracks` (in Steam: right-click Assetto Corsa → *Manage* → *Browse local files*, then open `content\tracks`).
* Choose the **Track** from the list. Its real name appears in grey underneath.
* Choose the **Layout** (GP, national, 24h…). Tracks with one layout show *(main layout)*.

### 2. Check the options (the defaults are fine)

Rest the mouse on any option and a note explains what it does.

![Tooltips explain every option](docs/screenshots/5-tooltip.png)

The ones you may want to change:

| Option | When to change it |
|---|---|
| **Distance from track edge** | Lower (0.9) to use more of the track and kerbs. Higher if AI cars run wide onto grass. |
| **Distance from walls** (Advanced) | Where a wall is right at the track edge, the AI car's centre keeps at least this far from it (default 2.5 m). Raise it (e.g. 3.5) if AI cars still brush walls. |
| **Kerbs count as track** | Turn off if the AI should stay off the kerbs completely. |
| **Drive the other way** | Only for reverse layouts. |
| **Also make the pit lane / AI hints** | Turn off to keep the track's own pit lane or hints. |
| **Top speed** | Set close to the top speed of the cars you race. |

### 3. Press **Generate**

This takes about 1 to 3 minutes (longer for very big tracks such as Le Mans or the Nordschleife). The **Log** tab shows what it is doing. Nothing in your game is changed yet.

![The log while generating](docs/screenshots/3-log.png)

### 4. Check the preview

When it finishes, the **Preview** tab shows the new line on the track:

* the **red** line is the racing line the AI cars drive (the caption above the map shows its slowest and fastest target speed);
* grey lines are the track edges the AI keeps inside;
* the **magenta dashed** line is the pit lane;
* the green dot and arrow show the start and the driving direction.

**Scroll** to zoom in where the mouse is, **drag** to move, **double-click** or press **Fit** to see the whole track again.

> **Road splits:** some tracks have extra roads (another layout, a service road). Usually the track's own map decides which way to go. If it can't, a window opens with each split circled in red. Pick **A** (orange line) or **B** (blue dashed line) for each one. Press **Show** to zoom in on a split, then press **OK**.

### 5. Press **Install into AC…**

A window lists every file, what it is for, and whether it is new or replaces a file the track already has.

![Install window](docs/screenshots/4-install.png)

* Untick any file you don't want to install.
* Leave **Keep a backup** on. Every replaced file is kept next to the new one as `name.bak-<date>`, so you can always go back.
* Close Assetto Corsa first, then press **Install**.

### 6. Try it in the game

Start a **Practice** or **Race** session with AI cars on that track. Generated files are also kept in the `ai_out` folder (**Open output folder** button).

### More cars: add pit boxes (optional)

A track only takes as many cars as it has pit boxes. To race with more, press **Add pit boxes…** (no need to generate first). A map of the pits opens:

* grey boxes are the track's own pit boxes, red boxes are the ones you add; outlined green are the track's grid spots, filled green the added ones;
* the track's own map picture (`map.png`) is laid over it, so you can see the real layout around the pits. Untick **Show the track map** to hide it;
* **Add a parallel row** puts the new boxes in a second row right beside the track's own one, starting next to box 0: each new box sits beside one of the track's boxes, at the same angle. This keeps cars inside the pit lane, where adding to the end of the row would run past it. **Side: Auto** puts the row on the pit lane surface only. It uses the lane side if the lane stays wide enough to drive past, otherwise behind the boxes. **Rows apart** is the distance between the two rows. Press it again for a third row;
* **Add to the row** puts the number of boxes you choose after the last box, then before the first one, at the same spacing and angle;
* or click on the map to put a box there;
* **drag any box** (pit box or grid spot, the track's own ones too) to move it. Turn the selected box with the **⟲ / ⟳** buttons, **Q / E**, or **Ctrl + mouse wheel** (Shift + wheel for 1°); **Turn round** or **F** flips it. Right-click an added box to delete it;
* **Ctrl + click** selects more than one box (Ctrl + click again takes one out, **Ctrl + A** selects every pit box). Drag any selected box and they all move together, keeping their places; turning turns each one where it stands, and Delete removes the added ones. A new parallel row comes out already selected, so you can drag the whole row into place;
* leave **Also add grid spots** on: a race needs a starting place for every car, so the grid is extended behind the track's own grid;
* press **Save into track…**. Close Assetto Corsa first.

The new boxes go into a small extra file (`ac_ailine_pits.kn5`) that the track loads. If you move or turn the track's own boxes, only their positions are changed in the track's model file, and the original file is kept as `<name>.kn5.bak-before-pit-editor`. **Put back where it was** undoes a move before you save. To take them out again, open **Add pit boxes…**, press **Remove all added**, then **Save into track…**. If AI cars use the pits, generate and install the pit lane again so it covers the new boxes.

---

## Troubleshooting

| Problem | What to do |
|---|---|
| `Install.bat` says Python is not recognised | Reinstall Python with **"Add python.exe to PATH"** ticked (Step 1). |
| The window doesn't open | Run `Install.bat` again, then try `Start GUI.bat`. To see the error message, open a command prompt in the folder and run `python -m ac_ailine.gui`. |
| The track isn't in the list | Make sure the tracks folder is `assettocorsa\content\tracks`. Encrypted tracks (some paid mods) can't be read. |
| AI cars brush the walls | Raise **Distance from walls** (Advanced, e.g. 3.5) and generate again. |
| AI is too slow in some corners | Generate without **AI hints**, or open `data\ai_hints.ini` in the track and delete that section (each one has a comment saying why it's there). |
| I want the old AI back | In the track's `ai` and `data` folders, delete the new file and remove `.bak-…` from the old file's name. |
| Content Manager still shows the old number of cars | Reopen the track in Content Manager. The count comes from the track's `ui_track.json`, which **Save into track…** updates. |

---

## For advanced users

### Install with pip

Python 3.9+:

```
pip install -r requirements.txt
```

### Command line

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

Always open `preview.png` before installing. It shows the detected track edges, the racing line in red, the pit lane, and the start point with an arrow for the driving direction.

### Useful options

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
| `--wall-clearance 2.5` | where a wall stands at the track edge, metres from the car's centre to the wall (*Distance from walls* in the window). `0` turns it off. |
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

### Limitations

* Encrypted or protected `.kn5` files (some paid mods) can't be read.
* Point-to-point tracks (hillclimbs) work: the walk stops where the road ends.
* The pit lane needs a pit lane surface (`IS_PITLANE=1`). If the pit entry or exit can't be reached over drivable surface, that end is joined to the racing line with a smooth curve instead. Check the dashed line in the preview.
* The line is minimum-curvature, which is a very good approximation of the fastest line. It is not a full lap-time optimisation with car physics, so it doesn't model late braking points per car.
* Road splits are found as islands enclosed by drivable road. A split whose branches only touch at a single point, with no enclosed island, isn't detected. Check the preview, and if needed use `--follow`.
* Junction handling is heuristic. Where a pit lane or run-off merges into the track over a very long distance, check the preview and raise `--margin` or use `--no-kerbs` if needed.

### Tests

`python tests/make_synthetic_track.py synthetic` builds two test tracks:

* a GP-style circuit with a hairpin, esses, chicane, kerbs, grass and a pit lane
* a figure-eight with a bridge

Running the generator on both checks the full pipeline.

### How it works (technical)

1. **Reads the track model.** It parses every `.kn5` in the track folder (or the files listed in `models_<layout>.ini`) and keeps only the physics meshes whose surface is drivable. Those are the meshes named `1ROAD…`, `1KERB…`, and any other key marked `IS_VALID_TRACK=1` in `data/surfaces.ini`. Grass, sand, walls and scenery are ignored.
   A mesh counts as the longest surface key it matches, so `01ASPHB` (run-off) is not confused with `01ASPH`. Surfaces flagged `IS_PITLANE=1` are excluded.
2. **Maps the drivable surface.** The road triangles are rasterised to a 0.3 m grid. Each cell stores the lowest and highest road height, so bridges and crossovers are treated as separate layers.
3. **Finds the route from the track's own map.** AC draws `map.png` from the track's original AI line, so it shows which way the lap goes. The tool traces it from the start grid (`data/map.ini` converts pixels to world positions; without it, the picture is lined up with the road automatically). The route must close into a lap and run on the road, otherwise it is not used. Some maps are older than the 3D model: a corner was rebuilt, but `map.png` still shows the old shape (`fn_barcelona`'s 2026 layouts still show the old, wider turn 10). Where the map's line leaves the road for more than 10 m, the tool follows the real road between the on-road points either side, and says so in the log. With a map, there are no road-split questions: no service roads, old banking or alternative layouts.
   The map's line also decides which part of a wide paved area is the track. Some tracks (Le Mans, for example) use the same asphalt for the circuit and for big run-off areas, other layouts' roads or service roads next to it. Where the paved area is much wider than the road nearby, only a band of the usual width around the map's line counts as track.
   **Racing surface:** many tracks mark aprons, run-off, gravel or service roads as valid in `surfaces.ini`. The racing line only uses the surfaces the route actually runs on, plus kerbs (`--all-surfaces` turns this off). A kerb marks the edge of the track: the track ends `--kerb-width` metres (default 0.5) onto the first kerb, even where the same asphalt continues behind it as run-off (common at chicanes, e.g. Le Mans). With the default `--margin` the AI's wheels just touch the kerbs instead of riding over them. Raised objects at the track edge (a surface that steps up more than 7 cm, such as a sausage kerb) are cut out of the track, with 0.4 m clearance around them. Narrow gaps such as drains or grilles across the track are filled in.
   **Without a usable map**, it traces the road surface instead: It starts at `AC_START_0`, using the grid slots to work out the driving direction. From there it walks forward, casting rays left and right to find both track edges, and stops when the loop closes. Widths that suddenly jump, for example at a pit entry, exit or run-off, are clamped. This keeps the pit lane from being treated as racing surface.
   **Road splits:** if the road divides around an island (two drivable routes, e.g. an alternative layout, a bypass or an access road), the tool works out both routes and saves `junctions.png`. It opens the picture and asks in the console which way to go at each split: **A** (orange, solid) or **B** (blue, dashed). Your answers are printed as a code such as `--choices BAA` so you can re-run without being asked again.
   If the track has a `map.png` that lines up with the road (even one that could not be traced into a full lap), it decides the splits itself: the branch that runs on the map's line (80 % or more of it) is the track, and the other one (a service road, run-off or another layout's road) is dropped without asking. If both branches are on the map, A is kept. You are only asked about splits the map does not cover, and those are shown with the map drawn in green under both routes. `--choices` still overrides the map.
4. **Optimises the racing line.** Every centreline node can slide sideways inside the track, keeping `--margin` metres from each edge. Where a wall or barrier (`WALL` meshes at road height) stands at the edge, it keeps `--wall-clearance` metres (default 2.5) from the wall instead: `--margin` is measured to the middle of the car, which is fine next to a kerb but leaves the car's side ~20 cm off a wall.
   First it finds the minimum-curvature line (∫κ² ds, L-BFGS-B with an analytic gradient). That line is smooth, but it treats turning on the approach to a corner as just as costly as turning at the apex, so it often stays near mid-track before a corner instead of swinging out to the far edge.
   It then runs grip-weighted passes. Curvature is weighted by how much lateral grip the car is using at that point (from the speed estimate), so turning mid-corner is expensive and moving across the track on the approach or exit is almost free. The result is the real-world line: out to the far edge before the corner, clip the apex, run out to the edge on exit. The pass with the best estimated lap is kept (on Spa, about 2 s faster than plain minimum curvature).
   It also keeps lane changes out of braking zones: the line moves to the outside before the braking point instead of crossing the track while the car brakes hard, which makes AI cars lock up or run wide. The speed estimate counts crests and compressions: over a crest the car goes light and has less grip, so it is slower there (Raidillon at Spa); a compression adds grip, but only half of it is counted. It brakes mostly in a straight line too, so the target speeds and brake points written into the line don't ask the AI to trail-brake at the limit.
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

### Pit box editor (technical)

AC finds pit boxes and grid spots by dummy name (`AC_PIT_n`, `AC_START_n`) in any kn5 the track loads. The editor (`ac_ailine/pitboxes.py`, window in `piteditor.py`) adds them without touching the track's own models:

* **Saving** writes `ac_ailine_pits.kn5` (`ac_ailine_pits_<layout>.kn5` for a layout). It holds only empty dummies: no textures, materials or meshes. A `[MODEL_n]` section loading it is added to `models.ini` (`models_<layout>.ini`), and `"pitboxes"` in the layout's `ui_track.json` is set to the new total. New dummies take the numbers the track does not use yet. The first time, the original `models.ini` and `ui_track.json` are kept as `….bak-before-pit-editor`. If the track had no `models.ini` (AC loads `<track>.kn5`), one is made with a marker line and removed again when all added boxes are.
* **Placing boxes:** each of the track's boxes is measured against the middle of the pit lane surface: distance along it, sideways offset, angle to it and height above the surface. New boxes repeat the median spacing, offset and angle. Each new box faces the pit lane's local direction, so a curved pit lane is followed. A box is not placed where the pit surface is narrower than 80 % of its width at the existing boxes (entry and exit tapers), or where the car would stick out onto the racing surface.
* **Parallel row:** each of the track's boxes gets a new one at the same distance along the pit lane middle and the same angle. Its sideways offset is the track box's own offset plus **Rows apart**. The default is the room one box takes across the row (car length and width turned by the row's angle) plus 1 m. The row starts beside box 0 and follows the numbering. Once every place beside the row is taken, the next row out (2×, 3× the distance) is tried; after that the rows carry on past the ends at the row's spacing. Every box stays off the racing surface and out of the narrowing entry / exit. On the lane side, the car must stand on the pit lane surface and leave at least 5 m to the far edge of the lane. **Auto** also requires the pit lane surface behind the boxes. Choosing **Behind the boxes** by hand drops that check, because garage floors are often not part of the pit surface.
* **Grid spots** are measured along the track's installed `fast_lane.ai`, or along the grid's own direction when there is none. A staggered grid repeats every two spots, so the left / right pattern carries on. Spots stay on the road.
* **Moving the track's own boxes:** the kn5 reader records where each dummy's local matrix is in the file and its parent's world matrix. Saving checks that those 64 bytes still hold what was read, keeps the original kn5 once as `….bak-before-pit-editor`, and writes the new local matrix (new world × inverse parent) in place. The file keeps its size and everything else in it.
* Added grid spots are kept when the number of pit boxes changes: missing ones are continued from the grid, extra ones are dropped from the back.
* **Map:** the `map.png` picture is drawn in its own colours (80 % opaque) at the place `data/map.ini` gives. Without a `map.ini` it is lined up with the road (`trackmap.map_overlay`) and left out if it doesn't fit.
* **Several boxes at once:** a single dragged pit box lines up with the row (if that option is on); a dragged selection moves freely by the same offset, so rows keep their shape, with each box's height taken from the surface under it.
* Re-opening the editor reads the boxes in `ac_ailine_pits.kn5` back as editable ones.

## Copyright and license

© 2026 [duongdt011099](https://github.com/duongdt011099). Released under the [MIT License](LICENSE).
