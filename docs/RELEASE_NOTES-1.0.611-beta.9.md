# XPTerrainBuilder 1.0.611-beta.9

**Beta 9 — a prerelease for outside testers.** Beta 9 is mostly about
**speed and reliability**: airports auto-patch several times faster, the app
keeps the whole machine busy during multi-tile builds, and a long list of
builds that used to fail or stall now complete. Coastlines, cliffs and sea
rocks also look much better. What needs testing most is building and flying
the airports you know, especially large ones with custom scenery packs, and
telling us whether anything got worse than in Beta 8. Read *Known issues*
first, and the
[testing guide](https://github.com/shizumaat/XPTerrainBuilder/blob/v1.0.611-beta.9/docs/TESTING-GUIDE.md)
for a first build, step by step.

## What this is

XPTerrainBuilder builds X-Plane photoscenery ("ortho" scenery): you pick
1°×1° tiles on a map, choose an imagery provider and build options, and it
produces the mesh, textures and DSF files X-Plane needs. It additionally
regrades paved airport surfaces to FAA/EASA/ICAO geometry instead of draping
them over raw elevation data, and reseats custom airport objects onto the
surface it built.

It is a fork and derivative of
**[Ortho4XP](https://github.com/oscarpilote/Ortho4XP) by Oscar Pilote**.

## What's new in Beta 9

### Performance

- **Big airports auto-patch several times faster.** Measured one at a time
  in the app: KATL about 13 minutes (was about 65), KDFW about 8 minutes (was
  about 27), RJTT about 21 minutes (was 62 to 92). Objects inside a building,
  such as terminal interiors, now simply move with their building instead of
  being analysed piece by piece #2206 #2176
- **Whole tiles build 1.5 to 2.5 times faster**, with identical output. For
  example KSDL's tile went from about 28 to about 13 minutes, CYHM's from
  about 29 to about 12, KBUF's from about 11 to about 6 #2206
- **The machine stays busy.** During a multi-tile build the CPU used to sit
  more than 80 % idle while tiles waited on downloads; now it is about 13 %
  idle. Map extracts, elevation and imagery each download once even when
  several tiles need them, waiting steps hand back their place, and light
  steps no longer queue behind one airport's heavy work #2254 #2267
- **Library scans no longer slow a running build** #2268
- **A stopped build resumes** where it left off instead of redoing every
  airport stage, and an airport that straddles two tiles is built once #2205
- **Faster individual steps:** the masks step uses every core (one slow tile
  went from 118 s to about 12 s), DSF writing is faster, and PAKT's
  package-object reading takes minutes instead of an hour #2269 #850 #1865
- **The Gateway airport question comes before the airport is built**, so
  accepting it no longer rebuilds the airport #2212
- **Rebuilds reuse more of the previous build**, including tiles whose
  rebuild data sits on your storage drive.
- **Downloads that trickle or stall give up and move on.** A base elevation
  download that crawls now falls back to another source, USGS lidar backs off
  and retries when the server is busy, and a regional map extract that was
  briefly unavailable is no longer marked missing for good #2211 #2295 #2299
- **The build ETA no longer climbs** for hours while a large map extract
  downloads #2218

### Airports and objects

- **Builds that used to fail now complete:** LEMO, GCXO, GCLA, OR81, 17S and
  KMCI #2298 #2296 #2297 #2353 #2352 #2378
- **Packages with many vegetation objects load again.** Tree and plant
  cards that sit on the same ground are written as one object file instead
  of one file each; MMUN's package went from about 21,000 object files,
  which X-Plane could not finish loading, to about 3,800 #2382
- **Terrain models in airport packages** (hills modelled as objects, as at
  LXGB): the app hides them where its own terrain matches, or tucks the
  ground under their rim, so they no longer float or sit in a moat. Adjust…
  can hide all of a package's terrain and rock objects #2216 #2217 #2272
- **TFFJ:** the runway's graded strip no longer cuts away the hill, the hill
  roads climb to meet it, and the hangar cut into the hill sits on a level
  pad #2275 #2276 #2293
- **Approach light gantries** (BGGH runway 04) stand at the runway end with
  their lights on top of the posts, no longer high in the approach path
  #2243
- **Spiky bumps between KMCO's bridges are gone** (from up to 5 m to under
  0.25 m) #2235
- **KDFW:** hiding a package bridge no longer takes about 100 terminal
  buildings with it #2203
- **Tunnel portals without a floor** (RJTT and others) stand on their mouth
  instead of floating about 4.5 m above it #2225
- **Helipads grade as flat pads at their own level**, with their aprons
  graded as airside.
- **Package edits that X-Plane would have refused are now written correctly**
  (TNCM's draped photos hidden, CYYZ's 3D trees written) #2291
- **Airports that cross a tile edge** no longer report a false "buildings not
  fitted" warning when the neighbour tile builds in the same run (LOWS) #2290
- **Draped photos split into unequal tiles** in a package are hidden as one
  grid.
- **Forests:** third-party flat 2D trees and old flat tree objects (for
  example OpenSceneryX at 3S7) are recognised and upgraded to X-Plane 12 3D
  trees #2300

### Roads, terrain and coast

- **Coastal rocks and sea stacks** (Haystack Rock, Castle Rock) keep their
  real height and shape, get X-Plane's cliff texture on their steep sides,
  and show rock where the photo shows only water. On the +45-124 tile 74 of
  83 rocks now stand at least half their real height (18 before) #2351 #2358
- **Sharper shorelines where 1 m to 5 m lidar exists:** the lidar's water
  edge replaces the map's coastline, with a "coastline band" of detailed
  elevation along the shore. Settings sets its detail near, mid and far from
  the airport, and says on the row when the current elevation level does not
  use it.
- **Shallow water:** working GEBCO and EMODnet depth sources, retried when a
  fetch fails, and depth-graded shallow water instead of a uniform mask
  (shallows between MMUN and MMIM) #2265
- **New elevation sources:** Mexico INEGI 1.5 m / 5 m sheets and 15 m model,
  São Paulo city 1 m lidar, Santa Catarina 1 m, ArcticDEM 2 m strips along
  coasts, and the USGS image service when the usual USGS search is down.
- **Cliff faces** offer two choices: X-Plane rock or the photo.

### App

- **Custom patches:** each airport with a custom patch can use it "As made"
  or switch to "Our auto patch".
- **Tile Settings and Pack choices… work during builds** #2303
- **Map search takes a list of tile coordinates** (+39-095, +48+002 …),
  mixed with airport codes, in both apps.
- **The Mac app no longer stops responding** while the map draws imagery
  #2310
- **Faster map and Storage on launch:** the map draws last session's state at
  once, and Storage opens with the last scan's figures while the packs are
  rescanned in parallel.
- **A tile X-Plane's World pack refused** shows "Built, not installed" with
  the cause and the next step, in the tile row, the map and the pane.
- **A memory wait reads "Waiting for memory"** in the tile row.
- **Fly mode:** "flight ready" now waits for the departure imagery, so no
  reload is needed after takeoff; imagery follow restarts after a stopped
  build; sharper imagery that arrives late is offered as a reload again
  #2256 #2322
- **The Favorite star responds at once**, and the live preview no longer marks
  squares "Reload scenery to see" that X-Plane already shows sharp.

### Stability

- **Engine crashes at launch are gone.** On macOS the engine's worker
  processes no longer crash at start (Beta 8 could leave a stack of
  XPTerrainBuilderEngine crash reports) #2259
- **The memory guard counts compressed memory**, so a heavy build can no
  longer drive the Mac into a kernel watchdog restart while free memory
  looked fine #2375
- **Memory held by a killed build is freed** instead of being lost until the
  Mac restarts (1 to 4 GB per block) #2354
- **A failed object stage is reported** in the build result instead of only
  in the log.
- **Releases no longer depend on live map servers** for their final check
  #2249

## Download and first launch

| Platform | Artifact |
| --- | --- |
| macOS 14+, **Apple Silicon only** | `XPTerrainBuilder-1.0.611-beta.9-mac.zip` |
| Windows 10/11 x64 | `XPTerrainBuilder-1.0.611-beta.9-win.zip` |
| Linux x86_64 (built on Ubuntu 22.04) | `XPTerrainBuilder-1.0.611-beta.9-linux.AppImage` (or `…-linux.tar.gz`) |

**macOS.** The app is signed with a Developer ID and notarized by Apple, so
there is nothing to bypass.

1. Quit X-Plane and any earlier XPTerrainBuilder, and unzip the download.
2. Move `XPTerrainBuilder.app` where you want it (e.g. `/Applications`).
3. Double-click it. **No Gatekeeper dialog is expected.**

If a dialog does appear — "cannot be opened because the developer cannot be
verified", "damaged", or any unverified-developer warning — the build you
have is not the signed one. **Report it** with the exact file name you
downloaded, rather than working around it.

macOS builds are **arm64 (Apple Silicon) only**. There is no Intel build.
macOS will ask once for access to removable volumes if your X-Plane folder,
data folder or storage tier is on an external drive; allow it, or the build
waits.

**Windows.** Unzip anywhere and run `XPTerrainBuilder.exe`. The app is not
code-signed yet, so SmartScreen warns about an unrecognized app: click
**More info → Run anyway**. Keep the folder contents together — the app is
portable, not installed.

**Linux.** Download the **AppImage**, make it executable, and run it:

```sh
chmod +x XPTerrainBuilder-1.0.611-beta.9-linux.AppImage
./XPTerrainBuilder-1.0.611-beta.9-linux.AppImage
```

If your system has no working FUSE, add `--appimage-extract-and-run`. The
**tar.gz** is the same build as a plain folder:

```sh
tar xzf XPTerrainBuilder-1.0.611-beta.9-linux.tar.gz
cd XPTerrainBuilder && chmod +x XPTerrainBuilder && ./XPTerrainBuilder
```

On a minimal system install the prerequisites first (both artifacts need
them):

```sh
sudo apt-get install -y libgl1 libegl1 libxkbcommon-x11-0 libxcb-cursor0 \
  libxcb-icccm4 libxcb-keysyms1 libxcb-shape0 p7zip-full
```

`p7zip-full` is required, not optional: installing scenery overlays
extracts 7-Zip archives, and the app refuses that step without it.

## The two folders

XPTerrainBuilder keeps everything writable in **one data folder**, and
installs finished scenery into **your X-Plane folder**. It asks for both on
first run.

- **Data folder** — imagery downloads, elevation and OSM caches, masks,
  built tiles, configuration, logs. Default `~/XPTerrainBuilderData` on
  every platform, deliberately outside the app so that updating the app is
  just replacing the app. Remembered in `~/.ortho4xp/data_root.txt`; the
  `ORTHO4XP_DATA_ROOT` environment variable overrides it. Already have a
  folder from an earlier beta or from Ortho4XP? Point the chooser at it;
  existing downloads, tiles and settings are used as they are.
- **X-Plane folder** — your X-Plane 12 installation. It must contain
  `Custom Scenery` and `Resources/default data/CIFP`; the app checks and
  tells you what is missing. Finished tiles go into the
  `zXPTerrainBuilder World` pack in `Custom Scenery`, and the airport data
  there is what the grading is computed against.

**Disk space.** Settings › Storage › Disk budget holds one budget for
everything the app stores and clears the least recently used tiles first;
an optional external drive (storage tier) takes sharp imagery and rebuild
data. Where on-demand loading is off, budget **3–8 GB per 1°×1° tile at
zoom level 16**, more at higher zoom, plus several GB of shared elevation
and OSM cache and a few GB of temporary space while a build runs.

## How to report a problem

On a failed tile, **Report this problem** fills most of this in for you.
Otherwise open an issue at <https://github.com/shizumaat/XPTerrainBuilder/issues>
and include, in this order:

1. **The version triple.** `VERSION.txt` at the root of your download has
   three lines — `app=`, `engine=`, `sha=`. Paste all three. The same three
   are in the app: **XPTerrainBuilder ▸ About XPTerrainBuilder** on macOS,
   **Help ▸ About** on Windows and Linux.
2. **Your platform** (macOS / Windows / Linux and version), **what you
   did**, which airport (ICAO) or tile coordinates, the imagery provider,
   and which custom scenery pack the airport comes from, if any.
3. **The log.**
   - macOS: `~/Library/Logs/XPTerrainBuilder/engine-stderr.log`
   - Windows and Linux: `<data folder>/logs/engine-stderr.log`
   - That file is the **latest build run only** (its first line names the
     time, the versions and the tiles); the five runs before it are
     `engine-stderr.1.log` (most recent) … `engine-stderr.5.log`.
   - plus the build console pane, copied (it has a copy button).
4. **Screenshots** from the sim of anything visibly wrong, with the airport
   and the rough position (a runway end and a distance, or the taxiway or
   stand name).

## Known issues (planned for Beta 10)

**Multi-level terminals.** How buildings with several floor levels are
seated, and how the ground is graded under them, is being redesigned for
Beta 10. Until then, some terminals with stacked or elevated pieces (decks,
piers, parking garages, island-wide package objects) can show floating or
sunken pieces, for example at MMUN, LEMD's central terminals, LGKR (Corfu)
town objects and RJTT's reclaimed island edges #2266 #2302 #2250 #2363

**Other airport terrain**

- EKVG: the runway is wrapped by a pavement the package draws as taxiway,
  turn pads cut into the safety area, a steep valley past the runway 30 end,
  and the access road and car park leave a cliff #2281 #2282 #2283
- TNCS: turn-around pads are not flat, a terrain model floats at the west
  runway end, and the hill road is cut below grade #2284 #2285 #2286
- TFFJ: terminal and apron sit too high, with a steep slope into the
  approach road #2274
- PHLI: the area north-west of the retaining wall is one flat level with no
  tunnels or trenches #2279
- Bridge and tunnel cases remain: CYYZ tunnel ramps, a taxiway over a tunnel
  and bridge-to-taxiway welds #2237–#2241; thin-walled cuts at KMSO and CYYZ
  #2356; ESSA embankments #2165; RJTT pier decks #2156; KIAH road cuts
  #2128; LFPG's two-level terminal #1717; GEML ground between runway 33 and
  the tunnel mouths #2348
- Airports spanning a tile edge can split a building group across the two
  tiles (EDDH terminal) #2129
- LPPD's bluff would benefit from better elevation data #2166
- An airport that straddles two tiles can be prepared again for the second
  tile, adding most of an hour at LFPG #2384
- Some airports are still slow: EDDF about 70 minutes, KMCI about 26 #1706
  #1951

**Imagery and app**

- Placeholders are still 512 px, so a whole-world install needs more disk
  than planned; 1 px colour placeholders are coming #2147
- Sharp imagery can end in a visible line over water #2049
- The live flight preview can draw a texture X-Plane does not use #2370
- With world-wide packs such as AEP or simHeaven, the overlap prompt appears
  on every build #2227
- Storage cleanup can remove a tile's map cache earlier than its setting and
  does not say why #2207

**Platforms**

- Windows and Linux builds are not code-signed; see the SmartScreen note
  above.
- macOS is Apple Silicon only.
