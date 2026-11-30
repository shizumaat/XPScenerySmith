import Testing
import Foundation
@testable import SceneryKit

@Suite struct OrthoKitTests {

    var engineRoot: URL {
        guard let url = Bundle.module.url(forResource: "Fixtures/FakeO4Engine", withExtension: nil) else {
            fatalError("FakeO4Engine fixture missing from test bundle")
        }
        return url
    }

    // MARK: Engine discovery

    @Test func engineLocateReadsVersion() {
        let engine = OrthoEngine.locate(at: engineRoot)
        #expect(engine != nil)
        #expect(engine?.version == "9.9.9")
        // A random folder is not an engine.
        #expect(OrthoEngine.locate(at: engineRoot.appendingPathComponent("Providers")) == nil)
    }

    @Test func tileStateScan() {
        let states = OrthoEngine.tileStates(
            inBaseFolder: engineRoot.appendingPathComponent("Tiles"))
        #expect(states.count == 2)
        let done = states.first { $0.key == "+47+011" }
        #expect(done?.hasDSF == true)
        #expect(done?.hasConfig == true)
        let started = states.first { $0.key == "-12-069" }
        #expect(started?.hasDSF == false)
        #expect(started?.hasConfig == false)
    }

    // MARK: Config values

    @Test func valueParsingByDeclaredType() {
        #expect(O4Value.parse("True", typeName: "bool") == .bool(true))
        #expect(O4Value.parse("17", typeName: "int") == .int(17))
        #expect(O4Value.parse("1.5", typeName: "float") == .double(1.5))
        #expect(O4Value.parse("BI", typeName: "str") == .string("BI"))
        // Legacy quoted strings are stripped like the engine does.
        #expect(O4Value.parse("\"BI\"", typeName: "str") == .string("BI"))
        // masks_width is declared list but written as a bare scalar.
        #expect(O4Value.parse("100", typeName: "list") == .int(100))
        let zones = O4Value.parse("[[[47.1, 11.2, 47.3, 11.4], 18, 'BI']]", typeName: "list")
        guard case .list(let outer) = zones, case .list(let zone) = outer.first else {
            Issue.record("zone_list did not parse as nested list")
            return
        }
        #expect(zone.count == 3)
        #expect(zone[1] == .int(18))
        #expect(zone[2] == .string("BI"))
    }

    @Test func valueRendering() {
        #expect(O4Value.bool(true).cfgLiteral == "True")
        #expect(O4Value.double(25000).cfgLiteral == "25000.0")
        #expect(O4Value.double(0.25).cfgLiteral == "0.25")
        let zone = O4Value.list([.list([.double(47.1), .double(11.2)]), .int(18), .string("BI")])
        #expect(zone.cfgLiteral == "[[47.1, 11.2], 18, 'BI']")
    }

    @Test func configFileRoundTrip() throws {
        var file = try OrthoConfigFile(contentsOf: engineRoot.appendingPathComponent(OrthoConfigNames.globalFileName))
        #expect(file.rawValues["verbosity"] == "2")
        #expect(file.rawValues["custom_unknown_key"] == "keepme")

        file.set("verbosity", to: .int(3))
        file.set("brand_new_key", to: .bool(false))
        #expect(file.rawValues["verbosity"] == "3")
        // Unknown keys and comments survive editing.
        #expect(file.lines.first == "# fixture global config")
        #expect(file.rawValues["custom_unknown_key"] == "keepme")
        #expect(file.rawValues["brand_new_key"] == "False")
    }

    @Test func typedValuesUseSchema() throws {
        guard let schema = OrthoConfigSchema.bundledSnapshot() else {
            Issue.record("bundled schema snapshot missing")
            return
        }
        let file = try OrthoConfigFile(contentsOf: engineRoot.appendingPathComponent(OrthoConfigNames.globalFileName))
        let values = file.values(schema: schema)
        #expect(values["verbosity"] == .int(2))
        #expect(values["curvature_tol"] == .double(2.5))
        #expect(values["default_website"] == .string("EUR"))
        #expect(values["custom_unknown_key"] == nil)
    }

    /// `airport_elevation_insets` is a three-valued enum since 2026-09-18
    /// and must render as the same picker `auto_patch` uses — same three
    /// options, same labels (spec §A.5, RULINGS 2026-09-18c/18e).
    @Test func insetsSettingIsTheAutoPatchEnum() {
        guard let schema = OrthoConfigSchema.bundledSnapshot() else {
            Issue.record("bundled schema snapshot missing")
            return
        }
        for name in ["airport_elevation_insets", "global_airport_elevation_insets",
                     "auto_patch"] {
            guard let variable = schema.vars[name] else {
                Issue.record("\(name) missing from the bundled snapshot")
                continue
            }
            #expect(variable.type == "str")
            #expect(variable.values == ["None", "ICAO", "All"])
            #expect(variable.default == .string("ICAO"))
            #expect(variable.label(forValue: "None") == "Off")
            #expect(variable.label(forValue: "ICAO") == "Airports with ICAO codes")
            #expect(variable.label(forValue: "All") == "All airports")
        }
    }

    /// A legacy `airport_elevation_insets=True`/`False` (the key was a bool
    /// until 2026-09-18) reads back as the mode the owner ruled, so the
    /// picker selects a real option and nothing can persist a bool.
    @Test func legacyBooleanModesMapToTheEnum() {
        guard let schema = OrthoConfigSchema.bundledSnapshot() else {
            Issue.record("bundled schema snapshot missing")
            return
        }
        let file = OrthoConfigFile(lines: [
            "airport_elevation_insets=True",
            "auto_patch=False",
            "default_website=EUR",
        ])
        let values = file.values(schema: schema)
        #expect(values["airport_elevation_insets"] == .string("ICAO"))
        #expect(values["auto_patch"] == .string("None"))
        // Untouched: a value already in `values`, and a non-mode setting.
        #expect(values["default_website"] == .string("EUR"))
        let off = OrthoConfigFile(lines: ["airport_elevation_insets=False"])
        #expect(off.values(schema: schema)["airport_elevation_insets"] == .string("None"))
        let kept = OrthoConfigFile(lines: ["airport_elevation_insets=All"])
        #expect(kept.values(schema: schema)["airport_elevation_insets"] == .string("All"))
    }

    // MARK: Schema

    @Test func bundledSnapshotDecodes() {
        guard let schema = OrthoConfigSchema.bundledSnapshot() else {
            Issue.record("bundled schema snapshot missing")
            return
        }
        #expect(!schema.engineVersion.isEmpty)
        #expect(schema.vars["default_zl"]?.type == "int")
        #expect(schema.vars["default_zl"]?.default == .int(16))
        #expect(schema.vars["cover_airports_with_highres"]?.label == "high_zl_airports")
        // The engine's words for a costly value (#2318), shown beside the row.
        let near = schema.vars["coastline_detail_near_m"]
        #expect(near?.warning(forValue: "1")?.isEmpty == false)
        #expect(near?.warning(forValue: "auto") == nil)
        for (key, _) in OrthoConfigSchema.groupOrder {
            #expect(!schema.variables(inGroup: key).isEmpty, "group \(key) empty")
        }
    }

    /// End-to-end run of the SHIPPED dump script against the fixture engine
    /// with the stock python3 — proves the O4_OSM_Utils stub path works and
    /// the emitted JSON decodes with our model.
    @Test func schemaDumpScriptRuns() throws {
        let python = URL(fileURLWithPath: "/usr/bin/python3")
        guard FileManager.default.fileExists(atPath: python.path),
              let script = OrthoBuildRunner.schemaDumpScriptURL() else { return }
        let process = Process()
        process.executableURL = python
        process.arguments = [script.path]
        process.currentDirectoryURL = engineRoot
        let out = Pipe()
        process.standardOutput = out
        process.standardError = Pipe()
        try process.run()
        let data = out.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        #expect(process.terminationStatus == 0)
        let schema = try OrthoConfigSchema.decode(from: data)
        #expect(schema.engineVersion == "9.9.9")
        #expect(schema.vars["curvature_tol"]?.default == .double(2.0))
        #expect(schema.vars["verbosity"]?.values == ["0", "1", "2", "3"])
        #expect(schema.groups["dsf"] == ["default_website", "default_zl", "zone_list"])
    }

    // MARK: Driver protocol

    @Test func buildEventParsing() {
        #expect(OrthoBuildEvent.parse(line: "@@O4|engine|1.40.13") == .engineVersion("1.40.13"))
        #expect(OrthoBuildEvent.parse(line: "@@O4|progress|2|57") == .progress(bar: 2, percent: 57))
        #expect(OrthoBuildEvent.parse(line: "@@O4|progress|1|101") == .progress(bar: 1, percent: 100))
        #expect(OrthoBuildEvent.parse(line: "@@O4|step|mesh|start") == .stepStarted("mesh"))
        #expect(OrthoBuildEvent.parse(line: "@@O4|step|dsf|ok") == .stepFinished("dsf", ok: true))
        #expect(OrthoBuildEvent.parse(line: "@@O4|step|vector|fail") == .stepFinished("vector", ok: false))
        #expect(OrthoBuildEvent.parse(line: "@@O4|exit|ok") == .exit(.ok))
        #expect(OrthoBuildEvent.parse(line: "@@O4|exit|stopped") == .exit(.stopped))
        #expect(OrthoBuildEvent.parse(line: "@@O4|stopping") == .stopping)
        #expect(OrthoBuildEvent.parse(line: "@@O4|fatal|engine import failed") == .fatal("engine import failed"))
        #expect(OrthoBuildEvent.parse(line: "Step 2 : Building mesh...") == .console("Step 2 : Building mesh..."))
        // Malformed marker lines degrade to console output, never crash.
        #expect(OrthoBuildEvent.parse(line: "@@O4|progress|x|y") == .console("@@O4|progress|x|y"))
    }

    @Test func buildJobEncodesDriverKeys() throws {
        let job = OrthoBuildJob(lat: 47, lon: 11, steps: ["vector", "mesh"],
                                provider: "BI", zl: 17, buildDir: "",
                                tileOverrides: ["curvature_tol": .double(1.0)],
                                appOverrides: ["verbosity": .int(2)])
        let data = try JSONEncoder().encode(job)
        let object = try #require(JSONSerialization.jsonObject(with: data) as? [String: Any])
        #expect(object["lat"] as? Int == 47)
        #expect(object["build_dir"] as? String == "")
        let tileOverrides = try #require(object["tile_overrides"] as? [String: Any])
        #expect(tileOverrides["curvature_tol"] as? Double == 1.0)
        let appOverrides = try #require(object["app_overrides"] as? [String: Any])
        #expect(appOverrides["verbosity"] as? Int == 2)
    }

    @Test func driverScriptShipsInBundle() {
        #expect(OrthoBuildRunner.driverScriptURL() != nil)
        #expect(OrthoBuildRunner.schemaDumpScriptURL() != nil)
    }

    @Test func tileFolderNaming() {
        #expect(OrthoEngine.tileFolderName(lat: 47, lon: 11) == "zOrtho4XP_+47+011")
        #expect(OrthoEngine.tileFolderName(lat: -12, lon: -69) == "zOrtho4XP_-12-069")
    }

    // MARK: JSON-lines engine protocol (dev engines)

    private func event(_ json: String) -> O4Event? {
        guard let object = (try? JSONSerialization.jsonObject(with: Data(json.utf8))) as? [String: Any]
        else { return nil }
        return O4Event.parse(object: object)
    }

    /// Lines from the engine repo's golden transcript test
    /// (tests/test_engine_jsonl.py) — the authoritative wire format.
    @Test func protocolEventParsing() throws {
        let hello = event(#"{"event":"EngineHello","ortho4xp_version":"1.50.0","protocol":"1.1","capabilities":["scan","build"],"seq":0,"ts":1.0}"#)
        #expect(hello == .hello(engineVersion: "1.50.0", protocolVersion: "1.1",
                                capabilities: ["scan", "build"]))
        let step = event(#"{"event":"StepProgress","lat":10,"lon":20,"step_key":"mesh","label":"triangulating","percent":12.5,"indeterminate":true,"seq":3,"ts":2.0}"#)
        #expect(step == .stepProgress(lat: 10, lon: 20, stepKey: "mesh",
                                      label: "triangulating", percent: 12.5,
                                      indeterminate: true))
        let state = event(#"{"event":"TileState","lat":10,"lon":20,"state":"done","label":"","percent":100.0,"seq":4,"ts":3.0}"#)
        #expect(state == .tileState(lat: 10, lon: 20, state: "done", label: "", percent: 100))
        // #598 (additive within 1.10): a stopped tile says what it is left
        // with; an engine that does not send the field decodes as "".
        let stopped = event(#"{"event":"TileState","lat":10,"lon":20,"state":"queued","label":"stopped","percent":0.0,"detail":"Stopped — the previous scenery is still active.","seq":4,"ts":3.0}"#)
        #expect(stopped == .tileState(lat: 10, lon: 20, state: "queued", label: "stopped", percent: 0,
                                      detail: "Stopped — the previous scenery is still active."))
        #expect(state == .tileState(lat: 10, lon: 20, state: "done", label: "", percent: 100, detail: ""))
        // #1326 (additive within 1.14): the tile's attempt number; an engine
        // that does not send it decodes as 0.
        let numbered = event(#"{"event":"StepProgress","lat":10,"lon":20,"step_key":"mesh","label":"triangulating","percent":12.5,"indeterminate":false,"attempt":2,"seq":3,"ts":2.0}"#)
        #expect(numbered == .stepProgress(lat: 10, lon: 20, stepKey: "mesh",
                                          label: "triangulating", percent: 12.5,
                                          indeterminate: false, attempt: 2))
        let stoppedFirst = event(#"{"event":"TileState","lat":10,"lon":20,"state":"queued","label":"stopped","percent":0.0,"attempt":1,"seq":4,"ts":3.0}"#)
        #expect(stoppedFirst == .tileState(lat: 10, lon: 20, state: "queued", label: "stopped",
                                           percent: 0, attempt: 1))
        #expect(step == .stepProgress(lat: 10, lon: 20, stepKey: "mesh", label: "triangulating",
                                      percent: 12.5, indeterminate: true, attempt: 0))
        let eta = event(#"{"event":"RunEta","elapsed_seconds":12.0,"remaining_seconds":null,"done_tiles":0,"total_tiles":2,"seq":5,"ts":4.0}"#)
        #expect(eta == .runEta(elapsedSeconds: 12, remainingSeconds: nil,
                               doneTiles: 0, totalTiles: 2))
        let done = event(#"{"event":"RunDone","done_count":1,"error_count":0,"cancelled":false,"seq":9,"ts":5.0}"#)
        #expect(done == .runDone(doneCount: 1, errorCount: 0, cancelled: false))
        // Unknown event types must degrade gracefully (additive protocol).
        #expect(event(#"{"event":"BrandNewThing","x":1}"#) == .unknown(event: "BrandNewThing"))
    }

    /// Issue #33 / insets-follow-patch-set-spec §D.3: a NEIGHBOUR tile's
    /// airport-insets pass is named in the StepProgress label (no new
    /// event); the label — a non-ASCII middle dot included — reaches the
    /// activity view verbatim, exactly as `json.dumps` writes it.
    @Test func neighbourInsetsPassLabelDecodesVerbatim() throws {
        let step = event(#"{"event":"StepProgress","lat":38,"lon":-10,"step_key":"vector","label":"vector data \u00b7 airport insets +38-011 (neighbour of +38-010)","percent":4.0,"indeterminate":false,"seq":7,"ts":2.0}"#)
        #expect(step == .stepProgress(
            lat: 38, lon: -10, stepKey: "vector",
            label: "vector data \u{00B7} airport insets +38-011 (neighbour of +38-010)",
            percent: 4.0, indeterminate: false))
    }

    /// H1 (Ortho4XP/docs/POSTMORTEM-20260831.md Task C): the per-airport
    /// auto-patch failure must reach the app. The event name is matched as a
    /// string literal against `class AutoPatchFailed` in the engine's
    /// events.py — this twin fails if either side is renamed.
    @Test func protocolAutoPatchFailedParsing() throws {
        let failed = event(#"{"event":"AutoPatchFailed","airport":"HECA","stage":"manifest","error":"build reported success but wrote no HECA_auto.patch.osm","lat":30,"lon":31,"seq":7,"ts":6.0}"#)
        #expect(failed == .autoPatchFailed(
            airport: "HECA", stage: "manifest",
            error: "build reported success but wrote no HECA_auto.patch.osm",
            lat: 30, lon: 31, code: ""))
        // The tile's own terminal event still follows, naming the airport.
        let done = event(#"{"event":"BuildDone","lat":30,"lon":31,"ok":false,"error":"auto-patch failed for HECA (manifest): wrote no patch","seq":8,"ts":7.0}"#)
        #expect(done == .buildDone(lat: 30, lon: 31, ok: false,
                                   error: "auto-patch failed for HECA (manifest): wrote no patch",
                                   failures: [], warnings: [], unpatchedAirports: [],
                                   notes: []))
    }

    @Test func protocolScanBatchParsing() throws {
        let batch = event(#"{"event":"ScanBatch","built":[[47,11,{"lat":47,"lon":11,"build_dir":"/t/zOrtho4XP_+47+011","dir_name":"zOrtho4XP_+47+011","dsf_present":true,"provider":"BI","zl":17,"has_zones":true,"custom_dem":"","mesh_date":1000.5,"imagery_date":null,"size_bytes":null}]],"installed":[[47,11],[48,11]],"seq":1,"ts":1.0}"#)
        guard case .scanBatch(let built, let installed, _) = batch else {
            Issue.record("not a ScanBatch")
            return
        }
        #expect(built.count == 1)
        #expect(installed.count == 2)
        let info = O4TileInfo(json: built[0].info)
        #expect(info?.provider == "BI")
        #expect(info?.zl == 17)
        #expect(info?.hasZones == true)
        #expect(info?.dsfPresent == true)
        #expect(info?.meshDate == 1000.5)
        #expect(info?.imageryDate == nil)
    }

    @Test func protocolScanBatchWorldRows() throws {
        // #2024: the World pack's states, one positional row per tile.
        let batch = event(#"{"event":"ScanBatch","built":[],"installed":[],"world":[[47,11,"mesh_lowres","adopted",0.25,"lean","Drive"],[48,11,"placeholder","",0,"",""],[49,11,"bogus","",0,"",""]],"seq":1,"ts":1.0}"#)
        guard case .scanBatch(_, _, let world) = batch else {
            Issue.record("not a ScanBatch")
            return
        }
        #expect(world.count == 2)
        #expect(world[0].tile == O4WorldTile(state: .meshLowRes, origin: "adopted", sharp: 0.25,
                                             source: "lean", volume: "Drive"))
        #expect(O4WorldStateText.cellText(world[0].tile)
                == "Mesh, 25% sharp · adopted · low-res copy here, full imagery on Drive")
        #expect(world[1].tile.state == .placeholder)
    }

    @Test func protocolEngineDetection() {
        // The fixture engine has no src/o4_engine — legacy driver path.
        let engine = OrthoEngine.locate(at: engineRoot)
        #expect(engine.map { OrthoEngineClient.engineSupportsProtocol($0) } == false)
    }
}
