import SwiftUI
import SceneryKit

/// The zoomable world map: night-chart styling (matching the app icon),
/// X-Plane's 1° tile grid, green built-tile squares, gray outlines of
/// other installed ortho packages, sectional-style airport marks, and
/// tile selection.
struct MapCanvasView: View {
    @EnvironmentObject var controller: AnalysisController
    @EnvironmentObject var buildModel: BuildModel
    @EnvironmentObject var buildActivity: BuildActivityModel
    /// Live provider imagery — observed so newly fetched tiles redraw the map.
    @EnvironmentObject var imagery: ImageryModel
    @ObservedObject var camera: ViewState<MapCamera>
    @ObservedObject var canvasSize: ViewState<CGSize>
    /// Build or Fly (observed: the Favorite stars are the Build map's, #2033).
    @ObservedObject var modes: AppModeModel

    private var overlays: MapOverlays { controller.mapOverlays }
    @AppStorage(MapFilter.storageKey) private var mapFilterStored = ""
    /// The Filter menu's items turned off (#2097).
    var mapFilter: MapFilter { MapFilter(stored: mapFilterStored) }

    /// `filter` (read once per frame) leaves this tile's World state, or
    /// built tile, on.
    func showsTile(_ coord: BuildModel.TileCoord, _ filter: MapFilter) -> Bool {
        var state = buildModel.worldTiles[coord]?.state
        let info = buildModel.built[coord]
        if info != nil, state == .nothing { state = nil }
        return filter.showsTile(state: state, pinned: buildModel.isFavorite(coord))
    }

    @State private var cursorText: String?
    @State private var cursorElevation: String?
    /// The pack outline under the cursor (#1316).
    @State private var cursorPack: String?
    /// #2226: the hover text over a tile the World pack refused.
    @State private var cursorRefused = ""
    /// The photo provider of the World tile under the cursor (#2018).
    @State private var cursorPhoto: String?
    @State private var elevationQuery: Task<Void, Never>?
    /// The live pan's anchor, keyed by its start (#2214, `MapPanAnchor`).
    @StateObject private var dragAnchor = ViewState<MapPanAnchor?>(nil)
    /// The airport layer's last plan (#817): rebuilt only when the camera,
    /// the viewport or the airport lists change.
    @StateObject private var airportPlans = AirportPlanCache()
    /// View ▸ text size (#827): the map's tile and airport labels follow it.
    @Environment(\.textScale) var textScale

    // Night-chart palette (the icon's world).
    static let ocean = Color(red: 0.043, green: 0.051, blue: 0.071)
    static let land = Color(red: 0.118, green: 0.133, blue: 0.161)
    static let coast = Color(red: 0.30, green: 0.36, blue: 0.44)
    static let grid = Color(red: 0.55, green: 0.63, blue: 0.75).opacity(0.18)
    static let gridMajor = Color(red: 0.55, green: 0.63, blue: 0.75).opacity(0.34)
    static let magenta = Color(red: 0.78, green: 0.25, blue: 0.47)
    static let defaultAirport = Color.gray.opacity(0.75)
    static let regionOutline = Color(white: 0.62).opacity(0.85)
    static let tintLandmark = Color(red: 0.30, green: 0.55, blue: 0.90) // landmark diamonds
    static let selection = Color.white

    // Build mode: our built tiles are green (their imagery shows in the
    // bottom-left tile label); the selection ring is the system accent
    // colour (TileSelectionRing); done/error/stopped badges are
    // green/red/orange; other installed ortho packages keep their gray
    // outline.
    static let buildSelection = Color(red: 1.0, green: 0.84, blue: 0.04) // #FFD60A
    /// A built tile is drawn by its World state (#2031, `MapKey.builtLook`):
    /// where it lives ("Requires <drive>", #1987) is a label, not a colour.
    /// A tile whose airport pack changed since the build (#1958): purple,
    /// dashed, with "Stale: ICAO" bottom-right (Qt: STALE_COLOR).
    static let staleTile = Color(red: 0.75, green: 0.35, blue: 0.95) // #BF5AF2
    /// The stale tile's dash, in points (Qt: O4_Qt_Map.STALE_DASH).
    static let staleDash: [CGFloat] = [6, 4]
    static let badgeDone = Color(red: 0.18, green: 0.62, blue: 0.36)     // #2E9E5B
    static let badgeError = Color(red: 0.90, green: 0.22, blue: 0.17)    // #E5372B
    static let badgeStopped = Color(red: 0.95, green: 0.58, blue: 0.10)  // #F29419
    /// The customized-settings dot (#1350); Qt SETTINGS_BADGE_COLOR.
    static let settingsBadge = Color(red: 0.04, green: 0.52, blue: 1.0)  // #0A84FF
    /// The custom-patch band (#1229); Qt CUSTOM_PATCH_COLOR.
    static let customPatchBand = Color(red: 1.0, green: 0.62, blue: 0.04)  // #FF9F0A

    var body: some View {
        GeometryReader { proxy in
            Canvas(rendersAsynchronously: false) { context, size in
                draw(context: context, size: size)
            }
            .overlay { PatchOverlay(model: buildModel.patchEdit, camera: camera) }
            .overlay { FlightRouteOverlay(model: buildModel.flightPlan, camera: camera) }
            .overlay { FlyMapOverlay(model: buildModel.fly, modes: buildModel.appMode, camera: camera) }
            .background(Self.ocean)
            .gesture(pan(size: proxy.size))
            .gesture(tileSelect(size: proxy.size))
            .overlay(ScrollZoomCatcher(
                onScroll: { location, delta in
                    zoom(by: pow(1.0035, delta), anchoredAt: location, size: proxy.size)
                },
                onMagnify: { location, magnification in
                    zoom(by: 1 + magnification, anchoredAt: location, size: proxy.size)
                },
                onRightClick: { location in
                    let point = camera.value.coordinate(of: location, in: proxy.size)
                    let coord = BuildModel.TileCoord(lat: Int(floor(point.lat)),
                                                     lon: Int(floor(point.lon)))
                    return TileContextMenu(coord: coord, folder: buildModel.tileRevealURL(coord),
                                           copies: buildModel.patchEdit.copyItems(at: location, camera: camera.value,
                                                                                  size: proxy.size),
                                           patch: buildModel.patchEdit,
                                           extra: buildModel.patchEdit.contextActions(lat: point.lat,
                                                                                      lon: point.lon),
                                           exportPackage: {
                                               let tiles = buildModel.selected.contains(coord)
                                                   ? Array(buildModel.selected) : [coord]
                                               TilePackageModel.shared.startExport(tiles, build: buildModel)
                                           },
                                           useHere: buildModel.useHereItem(coord))
                }
            ))
            .overlay(alignment: .topTrailing) { zoomControls }
            .overlay(alignment: .topLeading) {
                HStack(spacing: 0) {
                    TerrainPreviewButton(model: buildModel.patchEdit)
                    PatchModeToolbar(model: buildModel.patchEdit)
                }
            }
            .onContinuousHover { phase in
                switch phase {
                case .active(let location):
                    // The hand over open map (#1325); in Edit mode the patch
                    // layer sets it (a pointer over nodes and lines).
                    if !editLayerOwnsCursor { PatchShapePick.pointer(over: nil).cursor.set() }
                    let point = camera.value.coordinate(of: location, in: proxy.size)
                    cursorText = PatchNodeInspector.latLon(lat: point.lat, lon: point.lon)
                    cursorPack = buildModel.patchEdit.isShowing
                        ? buildModel.packOutlines.label(atLat: point.lat, lon: point.lon) : nil
                    let photo = O4WorldStateText.photoText(buildModel.worldTiles[
                        BuildModel.TileCoord(lat: Int(floor(point.lat)), lon: Int(floor(point.lon)))])
                    cursorPhoto = photo.isEmpty ? nil : photo
                    let refused = buildModel.notInstalled(
                        BuildModel.TileCoord(lat: Int(floor(point.lat)), lon: Int(floor(point.lon))))
                    cursorRefused = refused.map { $0.badge + "\n" + $0.why } ?? ""
                    queryElevation(lat: point.lat, lon: point.lon)
                case .ended:
                    NSCursor.arrow.set()
                    cursorText = nil
                    cursorPack = nil
                    cursorPhoto = nil
                    cursorRefused = ""
                    elevationQuery?.cancel()
                }
            }
            .help(cursorRefused)
            .overlay(alignment: .bottomLeading) { cursorReadout }
            .overlay(alignment: .bottomTrailing) {
                // The one key at the bottom-right, the ZL pill one row
                // above it (owner 2026-11-12T22:05Z; Qt: O4_Qt_Map_Key).
                VStack(alignment: .trailing, spacing: 6) {
                    ScanProgressChip()
                    zoomChip
                    MapKey(buildModel: buildModel, showBuildKinds: mapFilter.showsAnyTile,
                           mapWidth: proxy.size.width)
                }
                .padding(8)
            }
            .onAppear {
                // First layout: fit the world so the map fills the viewport
                // from the very first frame — no small-then-resize flash.
                let firstLayout = canvasSize.value == .zero
                if firstLayout {
                    camera.value = MapCamera.fitted(to: proxy.size)
                }
                canvasSize.value = proxy.size
                buildModel.patchEdit.layerHidden = !mapFilter.showsPatch
                controller.scheduleViewportUpdate()
                buildModel.patchEdit.viewportChanged(camera: camera.value, size: proxy.size,
                                                     overlays: overlays)
            }
            .onChange(of: mapFilterStored) {
                buildModel.patchEdit.layerHidden = !mapFilter.showsPatch // #2214
            }
            .onChange(of: proxy.size) {
                canvasSize.value = proxy.size
                var cam = camera.value
                cam.clamp(in: proxy.size)
                camera.value = cam
                controller.scheduleViewportUpdate()
            }
            // The canvas is the ONLY view observing the camera — the
            // debounced viewport recompute fans out to inspector/results
            // from the controller, so a drag frame redraws just the map.
            .onChange(of: camera.value) {
                controller.scheduleViewportUpdate()
                buildModel.patchEdit.viewportChanged(camera: camera.value, size: proxy.size,
                                                     overlays: overlays)
            }
        }
        .clipped()
    }

    /// Zoom keeping the geographic point under `anchor` fixed on screen.
    private func zoom(by factor: Double, anchoredAt anchor: CGPoint, size: CGSize) {
        var cam = camera.value
        let coord = cam.coordinate(of: anchor, in: size)
        cam.scale *= factor
        cam.clamp(in: size)
        cam.centerLon = coord.lon - (Double(anchor.x) - Double(size.width) / 2) / cam.scale
        cam.centerLat = MapCamera.latitude(
            mercatorY: MapCamera.mercatorY(lat: coord.lat)
                + (Double(anchor.y) - Double(size.height) / 2) / cam.scale)
        cam.clamp(in: size)
        camera.value = cam
    }

    // MARK: - Drawing

    private func draw(context: GraphicsContext, size: CGSize) {
        let cam = camera.value
        let (minLon, maxLon, minLat, maxLat) = visibleBounds(cam, size)

        // Land: 110m for world views; 50m rings (bbox-culled to the
        // viewport) once zoomed in enough to see the difference.
        var landPath = Path()
        if cam.scale > 7 && !LandData.detailedRings.isEmpty {
            for ring in LandData.detailedRings {
                guard ring.maxLon > minLon, ring.minLon < maxLon,
                      ring.maxLat > minLat, ring.minLat < maxLat,
                      let first = ring.points.first else { continue }
                landPath.move(to: cam.point(lon: first.x, lat: first.y, in: size))
                for pt in ring.points.dropFirst() {
                    landPath.addLine(to: cam.point(lon: pt.x, lat: pt.y, in: size))
                }
                landPath.closeSubpath()
            }
        } else {
            for ring in LandData.polygons {
                guard let first = ring.first else { continue }
                landPath.move(to: cam.point(lon: first.x, lat: first.y, in: size))
                for pt in ring.dropFirst() {
                    landPath.addLine(to: cam.point(lon: pt.x, lat: pt.y, in: size))
                }
                landPath.closeSubpath()
            }
        }
        context.fill(landPath, with: .color(Self.land))
        context.stroke(landPath, with: .color(Self.coast), lineWidth: 1)

        // Live imagery from the selected provider, over the vector land
        // (which stays visible while tiles stream in).
        drawImagery(context: context, size: size, cam: cam,
                    minLon: minLon, maxLon: maxLon, minLat: minLat, maxLat: maxLat)

        // No per-tile coverage tints: the map's whole vocabulary is
        // green = tiles we built, gray outlines = other installed ortho
        // packages (below). The old per-kind tint layer painted every
        // DSF tile of installed ortho/mesh packs in its own color —
        // orange over half a continent for a big ortho install.

        let filter = mapFilter
        drawBuildOverlays(context: context, size: size, cam: cam, filter: filter,
                          minLon: minLon, maxLon: maxLon, minLat: minLat, maxLat: maxLat)

        // Other installed ortho/mesh packages (SpainUHD, meshes, foreign
        // zOrtho tiles): gray boundary outlines showing their coverage and
        // overlap. Our own tiles are skipped — they are already the colored
        // squares (`SceneryRegion.isThirdParty`: our packs by name, the
        // engine scan's build dirs, links into the working dir).
        if filter.showsOtherOrtho {
            let basePath = buildModel.tileBaseFolder?.path
            let builtDirs = Set(buildModel.built.values.map(\.buildDir))
            var regionPath = Path()
            for region in overlays.regions
            where region.isThirdParty(builtDirs: builtDirs, basePath: basePath) {
                for edge in region.edges {
                    guard max(edge.a.lon, edge.b.lon) > minLon,
                          min(edge.a.lon, edge.b.lon) < maxLon,
                          max(edge.a.lat, edge.b.lat) > minLat,
                          min(edge.a.lat, edge.b.lat) < maxLat else { continue }
                    regionPath.move(to: cam.point(lon: edge.a.lon, lat: edge.a.lat, in: size))
                    regionPath.addLine(to: cam.point(lon: edge.b.lon, lat: edge.b.lat, in: size))
                }
            }
            context.stroke(regionPath, with: .color(Self.regionOutline), lineWidth: 1.5)
        }

        // Graticule: 10° always, 1° when zoomed in.
        drawGrid(context: context, size: size, cam: cam, step: 10, color: Self.gridMajor)
        if cam.scale > 14 {
            drawGrid(context: context, size: size, cam: cam, step: 1, color: Self.grid)
        }

        // Tile labels (#817): coordinate top-left on every tile, installed
        // imagery bottom-left, each on a pill — one zoom threshold for both.
        let bounds = (minLon: minLon, maxLon: maxLon, minLat: minLat, maxLat: maxLat)
        drawTileLabels(context: context, size: size, cam: cam, bounds: bounds,
                       built: buildModel.built.filter { showsTile($0.key, filter) },
                       orthoTiles: filter.showsOtherOrtho ? overlays.orthoTileKeys : nil,
                       orthoImagery: overlays.orthoImagery)

        // Airports by size (#817): large fields marked and labelled from
        // far out, small ones as you zoom in; labels never overlap. The
        // plan is cached per camera, so a redraw that moves nothing (an
        // imagery tile fading in) does not lay the labels out again.
        let overlays = self.overlays
        let plan = airportPlans.plan(
            for: .init(camera: cam, size: size, defaults: overlays.defaultAirports.count,
                       customs: overlays.airports.count, textScale: textScale,
                       filter: filter)
        ) {
            Self.makeAirportPlan(overlays: overlays, cam: cam, size: size, bounds: bounds,
                                 textScale: textScale, filter: filter)
        }
        drawAirports(plan, context: context)
        let showLabels = cam.scale > 26

        // Landmark pack marks: kind-colored diamonds at the pack's tile
        // centroid (tile-resolution until DSF placements are parsed). Only
        // once zoomed past world view — they'd be noise at 1:world.
        if cam.scale > 8 {
            for marker in overlays.markers {
                guard marker.lon > minLon - 1, marker.lon < maxLon + 1,
                      marker.lat > minLat - 1, marker.lat < maxLat + 1 else { continue }
                let p = cam.point(lon: marker.lon, lat: marker.lat, in: size)
                let r: CGFloat = cam.scale > 26 ? 5 : 3.5
                var diamond = Path()
                diamond.move(to: CGPoint(x: p.x, y: p.y - r))
                diamond.addLine(to: CGPoint(x: p.x + r, y: p.y))
                diamond.addLine(to: CGPoint(x: p.x, y: p.y + r))
                diamond.addLine(to: CGPoint(x: p.x - r, y: p.y))
                diamond.closeSubpath()
                let color = Self.tintLandmark.opacity(marker.status == .uninstalled ? 0.35 : 0.95)
                context.stroke(diamond, with: .color(color), lineWidth: max(1.4, r * 0.4))
                if showLabels {
                    context.draw(
                        Text(marker.packName.count > 22
                             ? marker.packName.prefix(21) + "…"
                             : marker.packName)
                            .font(.system(size: 9, design: .monospaced))
                            .foregroundStyle(color),
                        at: CGPoint(x: p.x, y: p.y - r - 8)
                    )
                }
            }
        }

    }

    /// Build mode's tile layers, mirroring the Qt map: built tiles in
    /// green (double inset border when installed in X-Plane, "PROV ZL*"
    /// center label), yellow selection (solid border = active tile,
    /// dashed = other selected), and per-tile progress ring badges.
    /// Web-mercator provider tiles on the (also web-mercator) canvas:
    /// every 256px tile projects to exactly one screen rect.
    private func drawImagery(context: GraphicsContext, size: CGSize, cam: MapCamera,
                             minLon: Double, maxLon: Double,
                             minLat: Double, maxLat: Double) {
        guard imagery.hasActiveSource else { return }

        // Tile zoom so one 256px tile is roughly screen resolution
        // (256·2^z/360 px per degree against the camera's scale).
        let idealZ = Int(ceil(log2(cam.scale * 360 / 256)))
        // One zoom below the source's floor the tiles come from the floor
        // (#2017, MapOverzoom.fetchZoom): never its off-season capture.
        let z = MapOverzoom.fetchZoom(viewZ: max(idealZ, 2),
                                      maxZ: min(imagery.activeMaxZL, 21),
                                      minZ: imagery.activeMinZL)
        let n = 1 << z

        let xMin = Int(floor(WebMercator.tileX(lon: minLon, z: z)))
        let xMax = Int(floor(WebMercator.tileX(lon: maxLon, z: z)))
        let yMin = max(Int(floor(WebMercator.tileY(lat: maxLat, z: z))), 0)
        let yMax = min(Int(floor(WebMercator.tileY(lat: minLat, z: z))), n - 1)
        guard xMax >= xMin, yMax >= yMin,
              (xMax - xMin + 1) * (yMax - yMin + 1) <= 400 else { return }

        /// Screen rect of a mercator tile (single rect, no warp) — used for
        /// low-res stand-ins.
        func tileRect(_ tz: Int, _ tx: Int, _ ty: Int) -> CGRect {
            let left = cam.point(lon: WebMercator.lon(tileX: Double(tx), z: tz),
                                 lat: 0, in: size).x
            let right = cam.point(lon: WebMercator.lon(tileX: Double(tx + 1), z: tz),
                                  lat: 0, in: size).x
            let top = cam.point(lon: 0, lat: WebMercator.lat(tileY: Double(ty), z: tz),
                                in: size).y
            let bottom = cam.point(lon: 0, lat: WebMercator.lat(tileY: Double(ty + 1), z: tz),
                                   in: size).y
            return CGRect(x: left, y: top, width: right - left, height: bottom - top)
        }

        /// One tile. The canvas is mercator like the imagery, so a tile
        /// maps to exactly one screen rect — no strip warping. Past the
        /// source's ceiling `cg` is the tile's ancestor (#1315): drawn over
        /// its own rect and clipped to the tile, which shows exactly the
        /// ancestor's sub-square, scaled up.
        func drawTile(_ cg: CGImage, x: Int, wrapped: Int, y: Int, alpha: CGFloat,
                      ancestor anc: MapOverzoom.Ancestor) {
            let dest = tileRect(z, x, y)
            guard dest.width > 0.1, dest.height > 0.1 else { return }
            var layer = context
            layer.opacity = alpha
            guard anc.z < z else {
                layer.draw(Image(decorative: cg, scale: 1), in: dest)
                return
            }
            let shift = (x - wrapped) / (1 << (z - anc.z))
            layer.clip(to: Path(dest))
            layer.draw(Image(decorative: cg, scale: 1), in: tileRect(anc.z, anc.x + shift, anc.y))
        }

        // Outgoing source, drawn from cache beneath the incoming one while
        // a switch cross-fades (no fetches for the old source).
        if imagery.crossfading {
            for y in yMin...yMax {
                for x in xMin...xMax {
                    let wrapped = ((x % n) + n) % n
                    if let hit = imagery.cachedDisplayImage(previous: true, z: z,
                                                            x: wrapped, y: y) {
                        drawTile(hit.image, x: x, wrapped: wrapped, y: y, alpha: 1,
                                 ancestor: hit.ancestor)
                    }
                }
            }
        }

        for y in yMin...yMax {
            for x in xMin...xMax {
                let wrapped = ((x % n) + n) % n
                if let (cg, alpha, anc) = imagery.displayImage(z: z, x: wrapped, y: y) {
                    // Blur-up stand-in beneath a tile still fading in.
                    if alpha < 1 {
                        drawAncestor(x: x, wrapped: wrapped, y: y, z: z,
                                     n: n, tileRect: tileRect)
                    }
                    drawTile(cg, x: x, wrapped: wrapped, y: y, alpha: alpha, ancestor: anc)
                } else {
                    // Not loaded yet: show the nearest cached lower zoom,
                    // upscaled — soft blur instead of a hard empty square.
                    drawAncestor(x: x, wrapped: wrapped, y: y, z: z,
                                 n: n, tileRect: tileRect)
                }
            }
        }

        func drawAncestor(x: Int, wrapped: Int, y: Int, z: Int, n: Int,
                          tileRect: (Int, Int, Int) -> CGRect) {
            var az = z, ax = wrapped, ay = y
            for _ in 0..<5 {
                guard az > 2 else { return }
                az -= 1; ax /= 2; ay /= 2
                if let cg = imagery.cachedImage(previous: false, z: az, x: ax, y: ay) {
                    let shift = (x - wrapped) / max(1 << (z - az), 1)
                    let parentRect = tileRect(az, ax + shift, ay)
                    let childRect = tileRect(z, x, y)
                    var layer = context
                    layer.clip(to: Path(childRect))
                    layer.draw(Image(decorative: cg, scale: 1), in: parentRect)
                    return
                }
            }
        }
    }

    private func drawBuildOverlays(context: GraphicsContext, size: CGSize, cam: MapCamera,
                                   filter: MapFilter,
                                   minLon: Double, maxLon: Double,
                                   minLat: Double, maxLat: Double) {
        func visible(_ coord: BuildModel.TileCoord) -> Bool {
            Double(coord.lon + 1) > minLon && Double(coord.lon) < maxLon
                && Double(coord.lat + 1) > minLat && Double(coord.lat) < maxLat
        }
        func rect(_ coord: BuildModel.TileCoord) -> CGRect {
            tileRect(lat: coord.lat, lon: coord.lon, cam: cam, size: size)
        }

        // What the World pack draws on each tile (#2024), under the
        // built-tile borders; a tile being built shows its progress only.
        // A stale built tile draws "Pack changed" in its place (#2031).
        MapWorldStates.draw(in: context, world: buildModel.worldTiles, visible: visible,
                            rect: rect, skip: { buildActivity.isBuilding($0)
                                || (buildModel.staleTiles[$0] != nil && buildModel.built[$0] != nil)
                                || !showsTile($0, filter) })

        // Built tiles: drawn by their World state (no fill — it obscures
        // the imagery preview); installed adds the double (inset)
        // border. The imagery
        // label is drawn with the tile labels (MapCanvasLabels, #817).
        // A tile being built draws as building only (#1736): its progress
        // badge, never the border of the DSF an earlier build left.
        for (coord, info) in buildModel.built
        where visible(coord) && !buildActivity.isBuilding(coord) && showsTile(coord, filter) {
            let r = rect(coord)
            // Its World band alone when the World pack lists it, else
            // "Full" (dotted when another tool built it); purple and dashed
            // when its airport pack changed since the build (#1958, #2031,
            // MapKey.builtLook). The Build History date filter dims built
            // tiles outside its period (#1226).
            let look = MapKey.builtLook(info, buildModel.worldTiles[coord],
                                        stale: buildModel.staleTiles[coord] != nil)
            let inWorld = look == nil
            let base = look.flatMap { MapKey.color($0.item) } ?? .clear
            let dim = buildModel.builtInHistoryRange(coord) ? 1.0 : 0.3
            // The shared fading band inside the edge (TileBand).
            if let look {
                TileBandDrawing.draw(in: context, rect: r, color: base, opacity: dim,
                                     dash: look.item == "stale" ? Self.staleDash
                                         : look.dotted ? MapWorldStates.otherToolDash : [])
            }
            if buildModel.installed.contains(coord), !inWorld {
                let d = TileBand.innerInset(px: r.width)
                context.stroke(Path(r.insetBy(dx: d, dy: d)),
                               with: .color(base.opacity(0.9 * dim)), lineWidth: 1.5)
            }
            // Mixed imagery sources: warning triangle in the bottom-right
            // corner (the Favorite star holds the top-right, #2033) so
            // affected tiles stand out at a glance (details + cleanup in
            // the selection pane's Imagery row).
            if buildModel.conflictTiles.contains(coord), r.width > 14 {
                let s = min(max(r.width * 0.16, 11), 20)
                context.draw(
                    Text(Image(systemName: "exclamationmark.triangle.fill"))
                        .font(.system(size: s))
                        .foregroundStyle(.yellow),
                    at: CGPoint(x: r.maxX - s * 0.7, y: r.maxY - s * 0.7))
            }
            // The Favorite star, top-right (#2033; Qt:
            // O4_Qt_Map_Favorite.draw_star): filled on a favorite (isFavorite),
            // outlined on the others; a click flips it (tileSelect).
            if modes.mode == .build {
                FavoriteStar.draw(in: context, rect: r, pinned: buildModel.isFavorite(coord))
            }
        }

        // Custom patch (#1229): a 4 pt orange band just inside the tile's
        // edge — the auto patch does not run for an airport of this tile
        // (Qt: O4_Qt_Map._draw_custom_patch_band).
        for coord in buildModel.customPatchTiles.keys where visible(coord) {
            let r = rect(coord)
            guard r.width > 8 else { continue }
            context.stroke(Path(r.insetBy(dx: 2, dy: 2)),
                           with: .color(Self.customPatchBand.opacity(0.85)), lineWidth: 4)
        }

        // Selection: the shared focus ring (TileSelectionRing, #1537) —
        // solid with a glow on the active tile, dashed on the others.
        for coord in buildModel.selected where visible(coord) {
            TileSelectionRing.draw(in: context, rect: rect(coord),
                                   active: coord == buildModel.activeTile)
        }

        // Customized settings (#1350): a blue dot in the top-left corner
        // of a built or selected tile, sized in screen points (8-14) like
        // the warning triangle (Qt: O4_Qt_Map._draw_settings_badge).
        for coord in buildModel.customizedTiles
        where visible(coord) && (buildModel.built[coord] != nil || buildModel.selected.contains(coord)) {
            let r = rect(coord)
            guard r.width > 14 else { continue }
            let d = min(max(r.width * 0.11, 8), 14)
            let dot = Path(ellipseIn: CGRect(x: r.minX + d / 2, y: r.minY + d / 2,
                                             width: d, height: d))
            context.fill(dot, with: .color(Self.settingsBadge))
            context.stroke(dot, with: .color(.white), lineWidth: 1.5)
        }

        // Progress badges: rings at tile centers during a run.
        for (coord, progress) in buildActivity.badges where visible(coord) {
            drawBadge(context: context, rect: rect(coord), progress: progress)
        }

        // A built tile the World pack refused (#2226): the orange "!", over
        // the done badge or alone after the run (Qt:
        // O4_Qt_Map._draw_not_installed_badge).
        for failure in buildModel.worldTilesWaiting?.failed ?? [] {
            let coord = BuildModel.TileCoord(lat: Int(failure.tile.prefix(3)) ?? 0,
                                             lon: Int(failure.tile.dropFirst(3)) ?? 0)
            guard visible(coord), buildModel.built[coord] != nil, showsTile(coord, filter) else { continue }
            let r = rect(coord)
            let state = buildActivity.badges[coord]?.state
            guard r.width > 14, state == nil || state == .done else { continue }
            let radius = min(max(min(r.width, r.height) * 0.18, 9), 22)
            context.fill(Path(ellipseIn: CGRect(x: r.midX - radius, y: r.midY - radius,
                                                width: radius * 2, height: radius * 2)),
                         with: .color(Self.badgeStopped))
            context.draw(Text("!").font(.system(size: radius, weight: .bold))
                            .foregroundStyle(.white), at: CGPoint(x: r.midX, y: r.midY))
        }
    }

    private func drawBadge(context: GraphicsContext, rect: CGRect, progress: TileProgress) {
        let radius = min(max(min(rect.width, rect.height) * 0.18, 9), 22)
        let center = CGPoint(x: rect.midX, y: rect.midY)
        func circle(_ r: CGFloat) -> Path {
            Path(ellipseIn: CGRect(x: center.x - r, y: center.y - r, width: r * 2, height: r * 2))
        }
        switch progress.state {
        case .queued:
            context.stroke(circle(radius),
                           with: .color(.white.opacity(0.9)),
                           style: StrokeStyle(lineWidth: 2, dash: [3, 3]))
        case .active, .indeterminate:
            context.stroke(circle(radius), with: .color(.white.opacity(0.25)), lineWidth: 3)
            var arc = Path()
            let sweep = progress.state == .indeterminate ? 0.25 : max(progress.percent / 100, 0.02)
            arc.addArc(center: center, radius: radius,
                       startAngle: .degrees(-90), endAngle: .degrees(-90 + 360 * sweep),
                       clockwise: false)
            context.stroke(arc, with: .color(Self.buildSelection), lineWidth: 3)
            if progress.state == .active {
                context.draw(
                    Text("\(Int(progress.percent))")
                        .font(.system(size: 9, weight: .semibold, design: .monospaced))
                        .foregroundStyle(.white),
                    at: center)
            }
        case .done:
            context.fill(circle(radius), with: .color(Self.badgeDone))
            context.draw(Text("✓").font(.system(size: radius, weight: .bold))
                            .foregroundStyle(.white), at: center)
        case .error:
            context.fill(circle(radius), with: .color(Self.badgeError))
            context.draw(Text("!").font(.system(size: radius, weight: .bold))
                            .foregroundStyle(.white), at: center)
        case .stopped:
            context.fill(circle(radius), with: .color(Self.badgeStopped))
            context.draw(Text("■").font(.system(size: radius, weight: .bold))
                            .foregroundStyle(.white), at: center)
        }
        if rect.width > 90, !progress.label.isEmpty, progress.state != .done {
            let label = progress.state == .active
                ? "\(progress.label) · \(Int(progress.percent))%" : progress.label
            context.draw(
                Text(label)
                    .font(.system(size: 9, design: .monospaced))
                    .foregroundStyle(.white.opacity(0.85)),
                at: CGPoint(x: center.x, y: center.y + radius + 10))
        }
    }

    private func visibleBounds(_ cam: MapCamera, _ size: CGSize) -> (Double, Double, Double, Double) {
        let halfW = Double(size.width) / 2 / cam.scale
        let halfH = Double(size.height) / 2 / cam.scale
        let yCenter = MapCamera.mercatorY(lat: cam.centerLat)
        return (cam.centerLon - halfW, cam.centerLon + halfW,
                MapCamera.latitude(mercatorY: yCenter - halfH),
                MapCamera.latitude(mercatorY: yCenter + halfH))
    }

    func tileRect(lat: Int, lon: Int, cam: MapCamera, size: CGSize) -> CGRect {
        let topLeft = cam.point(lon: Double(lon), lat: Double(lat + 1), in: size)
        let bottomRight = cam.point(lon: Double(lon + 1), lat: Double(lat), in: size)
        return CGRect(x: topLeft.x, y: topLeft.y,
                      width: bottomRight.x - topLeft.x, height: bottomRight.y - topLeft.y)
    }

    private func drawGrid(context: GraphicsContext, size: CGSize, cam: MapCamera,
                          step: Int, color: Color) {
        let (minLon, maxLon, minLat, maxLat) = visibleBounds(cam, size)
        var path = Path()
        var lon = Int(floor(minLon / Double(step))) * step
        while Double(lon) <= maxLon {
            let x = cam.point(lon: Double(lon), lat: 0, in: size).x
            path.move(to: CGPoint(x: x, y: 0))
            path.addLine(to: CGPoint(x: x, y: size.height))
            lon += step
        }
        var lat = Int(floor(minLat / Double(step))) * step
        while Double(lat) <= maxLat {
            let y = cam.point(lon: 0, lat: Double(lat), in: size).y
            path.move(to: CGPoint(x: 0, y: y))
            path.addLine(to: CGPoint(x: size.width, y: y))
            lat += step
        }
        context.stroke(path, with: .color(color), lineWidth: 0.5)
    }

    // MARK: - Gestures

    /// The patch editor's Edit layer is over the map and sets the cursor.
    private var editLayerOwnsCursor: Bool {
        let patch = buildModel.patchEdit
        return patch.mode == .edit && patch.isShowing && patch.geometry != nil && patch.document != nil
    }

    /// A drag on open map pans (#1325: every map view, a closed hand while
    /// it does); a click selects a tile; right click is the tile menu.
    private func pan(size: CGSize) -> some Gesture {
        DragGesture(minimumDistance: 3)
            .onChanged { value in
                let held = MapPanAnchor.current(dragAnchor.value, start: value.startLocation,
                                                camera: camera.value)
                if held != dragAnchor.value {
                    dragAnchor.value = held
                    PatchShapePick.pointer(over: nil, panning: true).cursor.set()
                }
                let anchor = held.camera
                var cam = anchor
                cam.centerLon = anchor.centerLon - Double(value.translation.width) / anchor.scale
                cam.centerLat = MapCamera.latitude(
                    mercatorY: MapCamera.mercatorY(lat: anchor.centerLat)
                        + Double(value.translation.height) / anchor.scale)
                cam.clamp(in: size)
                camera.value = cam
            }
            .onEnded { _ in
                dragAnchor.value = nil
                PatchShapePick.pointer(over: nil).cursor.set()
            }
    }

    /// Build mode, Qt semantics: click = select that tile (and make it
    /// active), ⌘-click = toggle in a multi-selection, ⇧-click = contiguous
    /// rectangle from the active tile. In the Fly view a click may fill
    /// From / To instead (`FlyModel.mapClick`, #2026). Modifiers come from AppKit at event
    /// time — SwiftUI tap gestures don't carry them.
    private func tileSelect(size: CGSize) -> some Gesture {
        SpatialTapGesture(count: 1)
            .onEnded { value in
                let flags = NSEvent.modifierFlags
                let coord = camera.value.coordinate(of: value.location, in: size)
                // The Fly view: a click fills From / To (#2026).
                if buildModel.appMode.mode == .fly,
                   buildModel.fly.mapClick(lat: Int(floor(coord.lat)), lon: Int(floor(coord.lon)),
                                           command: flags.contains(.command),
                                           custom: overlays.airports.map {
                                               ($0.icao, $0.info.latitude, $0.info.longitude)
                                           }) {
                    return
                }
                let tile = BuildModel.TileCoord(lat: Int(floor(coord.lat)), lon: Int(floor(coord.lon)))
                // A built tile's Favorite star (#2033): the click flips it.
                if modes.mode == .build, showsTile(tile, mapFilter),
                   buildModel.built[tile] != nil, !buildActivity.isBuilding(tile),
                   FavoriteStar.hit(value.location,
                                    in: tileRect(lat: tile.lat, lon: tile.lon, cam: camera.value, size: size)) {
                    Task { _ = await buildModel.setImageryPinned(tile, !buildModel.isFavorite(tile)) }
                    return
                }
                buildModel.click(lat: tile.lat, lon: tile.lon,
                                 command: flags.contains(.command),
                                 shift: flags.contains(.shift))
            }
    }

    // MARK: - Chrome

    /// Unobtrusive scan progress while the map populates live. Leaf view
    /// observing ProgressModel so its ticks never redraw the canvas.
    struct ScanProgressChip: View {
        @EnvironmentObject var progress: ProgressModel

        var body: some View {
            if let p = progress.scanProgress {
                HStack(spacing: 6) {
                    ProgressView(value: Double(p.done), total: Double(max(p.total, 1)))
                        .frame(width: 90)
                        .controlSize(.mini)
                    Text("\(p.done.formatted())/\(p.total.formatted())")
                        .font(.caption2.monospacedDigit())
                        .foregroundStyle(.white.opacity(0.8))
                }
                .padding(6)
                .background(.black.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))
                .help("Scanning Custom Scenery — the map fills in as packages are found")
            }
        }
    }

    /// Bottom-left readout: the cursor position in the node format (#1308),
    /// the elevation, the photo provider of the World tile under it
    /// (#2018) and the pack outline under it (#1316; Qt's
    /// `O4_Qt_Cursor_Readout.readout_text`).
    @ViewBuilder
    private var cursorReadout: some View {
        if let cursorText {
            Text(([cursorText] + [cursorElevation, cursorPhoto,
                                  cursorPack.map { "pack: \($0)" }].compactMap { $0 })
                .joined(separator: " · "))
                .font(.caption.monospacedDigit())
                .foregroundStyle(.secondary)
                .textSelection(.enabled)
                .padding(.horizontal, 9)
                .padding(.vertical, 4)
                .background(.ultraThinMaterial, in: Capsule())
                .padding(8)
        }
    }

    /// Asks the engine once the cursor rests (150 ms), again while it
    /// reports a source still loading; never on every move.
    private func queryElevation(lat: Double, lon: Double) {
        elevationQuery?.cancel()
        cursorElevation = nil
        guard let client = buildModel.patchEditorClient() else { return }
        let coord = BuildModel.TileCoord(lat: Int(floor(lat)), lon: Int(floor(lon)))
        let buildDir = buildModel.tileFolder(coord)?.path
        elevationQuery = Task { @MainActor in
            var delay: UInt64 = 150_000_000
            for _ in 0..<20 {
                try? await Task.sleep(nanoseconds: delay)
                if Task.isCancelled { return }
                guard let reply = try? await client.cursorElevation(lat: lat, lon: lon, buildDir: buildDir),
                      !Task.isCancelled else { return }
                cursorElevation = reply.readout
                if !reply.isPending { return }
                delay = 400_000_000
            }
        }
    }

    /// Bottom-right badge: the tile zoom level the current view equates to,
    /// so what's on screen correlates with the Build ZL setting. Flags when
    /// the view has out-zoomed the imagery source's ceiling, with the
    /// overzoom factor (#1315; `MapOverzoom.badgeText`, the Qt badge's text).
    private var zoomChip: some View {
        let viewZL = max(2, Int(ceil(log2(camera.value.scale * 360 / 256) - 1e-6)))
        // The ceiling actually drawn at the view centre: past tiles the
        // server answered "no imagery here" it is lower than declared (#1540).
        let cam = camera.value
        let sourceMax = imagery.hasActiveSource
            ? imagery.drawnMaxZL(lat: cam.centerLat, lon: cam.centerLon) ?? imagery.activeMaxZL
            : nil
        let atLimit = sourceMax.map { viewZL > $0 } ?? false
        return HStack(spacing: 5) {
            if atLimit {
                Image(systemName: "eye.trianglebadge.exclamationmark")
            }
            Text(MapOverzoom.badgeText(viewZL: viewZL, source: imagery.activeLabel,
                                       maxZL: sourceMax))
                .fontWeight(.semibold)
        }
        .font(.caption.monospacedDigit())
        .foregroundStyle(atLimit ? Color.orange : Color.secondary)
        .padding(.horizontal, 9)
        .padding(.vertical, 4)
        .background(.ultraThinMaterial, in: Capsule())
        .help(atLimit
              ? "The view is zoomed past the imagery source's finest zoom level — its finest tiles are scaled up (overzoom), so they look soft. Builds at higher ZLs would upscale the same data."
              : "The imagery zoom level matching the current view — compare with the Detail setting (ZL) in the Build pane.")
    }

    /// Horizontal segmented-style zoom control: − and + in separate
    /// sections (Photos/Preview convention: minus left, plus right), each
    /// with a full-size HIG hit target instead of a bare glyph, then
    /// "Center on aircraft" (#2016).
    private var zoomControls: some View {
        HStack(spacing: 0) {
            Button { zoom(by: 1 / 1.5) } label: {
                Image(systemName: "minus")
                    .frame(width: 30, height: 24)
                    .contentShape(Rectangle())
            }
            .help("Zoom out")
            Divider()
                .frame(height: 16)
            Button { zoom(by: 1.5) } label: {
                Image(systemName: "plus")
                    .frame(width: 30, height: 24)
                    .contentShape(Rectangle())
            }
            .help("Zoom in (drag the map to pan)")
            Divider()
                .frame(height: 16)
            CenterOnAircraftButton(model: buildModel.fly, camera: camera, canvasSize: canvasSize)
        }
        .buttonStyle(.borderless)
        .background(.black.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))
        .padding(8)
    }

    private func zoom(by factor: Double) {
        var cam = camera.value
        cam.scale *= factor
        cam.clamp(in: canvasSize.value)
        camera.value = cam
    }
}
