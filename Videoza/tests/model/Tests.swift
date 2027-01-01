import Foundation

nonisolated(unsafe) var passed = 0, failed = 0
nonisolated func check(_ ok: Bool, _ what: String) {
    if ok { passed += 1 } else { failed += 1; print("FAIL: \(what)") }
}

@main struct Tests {
    static func main() throws {
        // --- a project with Videoza's additions survives a save and a load ---
        var p = VEProject(name: "Test")
        var clip = VEClip(mediaId: "m1", kind: .video, sourceRange: VERange(start: 0, duration: 5 * VETimeUtil.second))
        var fx = VZClipFX()
        fx.adjust.brightness = 0.3; fx.adjust.vignette = 0.5
        fx.shape.waist = -0.4; fx.shape.eyes = 0.2
        fx.makeup = VZMakeup.looks[3].makeup
        fx.skin.hair = 0.7; fx.skin.hairColor = VZColor(0.2, 0.4, 0.9)
        fx.lens.amount = 0.42
        fx.warps = [VZWarpPoint()]
        fx.backdrop.kind = "blur"
        clip.fx = fx
        let plain = VEClip(mediaId: "m2", kind: .video, sourceRange: VERange(start: 0, duration: 2 * VETimeUtil.second))
        p.tracks.main = [clip, plain]
        var text = VZOverlay(kind: .text); text.text = "Hello"; text.start = VETimeUtil.second; text.duration = 2 * VETimeUtil.second
        var sticker = VZOverlay(kind: .sticker); sticker.stickerKey = "santa"; sticker.animIn = "pop"
        p.tracks.vzOverlays = [text, sticker]
        VZNotes.note(["m1": VZNotes.Source(tags: ["beach", "Ana"], origin: "People/Ana/a.mov"),
                      "m2": VZNotes.Source(tags: ["ana", "2026"], origin: "People/Ana/b.mov"),
                      "m3": VZNotes.Source(tags: ["unused"], origin: "x.mov")],
                     folderRel: "People/Ana", marker: "MARK", in: &p.extra)
        VZNotes.setExtraTags(["edited"], in: &p.extra)

        let enc = JSONEncoder(); enc.dateEncodingStrategy = .iso8601; enc.outputFormatting = [.sortedKeys]
        let dec = JSONDecoder(); dec.dateDecodingStrategy = .iso8601
        let data = try enc.encode(p)
        let q = try dec.decode(VEProject.self, from: data)
        check(q.tracks.main.count == 2, "clips kept")
        check(q.tracks.main[0].fx == fx, "a clip's effects round-trip")
        check(q.tracks.main[1].fx == nil, "a clip without effects has none")
        check(q.tracks.vzOverlays == p.tracks.vzOverlays, "overlays round-trip")
        check(q.extra == p.extra, "notes round-trip")
        let json = String(data: data, encoding: .utf8) ?? ""
        check(json.contains("\"vz\":{\"adjust\""), "effects are stored under the clip's \"vz\" key")
        check(!json.contains("\"vz\":null"), "no empty effects key written")
        // twice the same bytes
        check(try enc.encode(q) == data, "saving what was loaded gives the same bytes")

        // an identity fx is not written at all
        var r = p; r.tracks.main[0].fx = VZClipFX()
        let rj = String(data: try enc.encode(r), encoding: .utf8) ?? ""
        check(!rj.contains("\"vz\":{\"adjust\""), "untouched effects are left out of the file")

        // a document from an older build (no vz, no overlays) opens
        var old = try JSONSerialization.jsonObject(with: data) as! [String: Any]
        var tracks = old["tracks"] as! [String: Any]
        tracks.removeValue(forKey: "vzOverlays")
        var main = tracks["main"] as! [[String: Any]]
        main[0].removeValue(forKey: "vz")
        tracks["main"] = main; old["tracks"] = tracks
        let o = try dec.decode(VEProject.self, from: JSONSerialization.data(withJSONObject: old))
        check(o.tracks.vzOverlays.isEmpty && o.tracks.main[0].fx == nil, "a document without Videoza's keys opens")

        // a later build's unknown fields don't stop a load; missing ones take defaults
        let partial = #"{"adjust":{"brightness":0.5,"somethingNew":3},"lens":{"amount":0.2},"future":true}"#
        if let f = try? dec.decode(VZClipFX.self, from: Data(partial.utf8)) {
            check(f.lens.amount == 0.2 && f.shape.isZero && f.makeup.isZero, "partial effects decode with defaults")
            check(f.adjust.brightness == 0.5, "known values kept beside unknown ones")
        } else { check(false, "partial effects decode") }
        let partialOverlay = #"{"kind":"text","text":"Hi"}"#
        if let ov = try? dec.decode(VZOverlay.self, from: Data(partialOverlay.utf8)) {
            check(ov.text == "Hi" && ov.duration == 3 * VETimeUtil.second && ov.effect == "plain", "a sparse overlay decodes with defaults")
        } else { check(false, "sparse overlay decodes") }

        // every sparse piece opens (one missing key must never reset a whole tool)
        for (name, json) in [("adjust", #"{"brightness":0.5}"#), ("shape", #"{"waist":-0.4,"new":1}"#), ("makeup", #"{"lips":0.6}"#),
                             ("skin", #"{"hair":0.7}"#), ("lens", #"{"amount":0.4}"#), ("backdrop", #"{"kind":"blur"}"#)] {
            let whole = "{\"\(name)\":\(json)}"
            let f = try? dec.decode(VZClipFX.self, from: Data(whole.utf8))
            check(f != nil && f?.isIdentity == false, "a sparse \(name) keeps its value")
        }
        if let f = try? dec.decode(VZClipFX.self, from: Data(#"{"warps":[{"kind":"twirl"}],"makeup":{"lips":0.6}}"#.utf8)) {
            check(f.warps.count == 1 && f.warps[0].kind == "twirl" && f.warps[0].radius == 0.25, "a sparse contort point takes defaults")
            check(f.makeup.lips == 0.6 && f.makeup.lipsColor == VZMakeup().lipsColor && f.makeup.strength == 1, "sparse makeup takes default colours")
        } else { check(false, "sparse contort decodes") }
        // the save names are the properties' own (encoding is the synthesized one)
        var named = VZAdjust(); for (i, f) in VZAdjust.fields.enumerated() { named[keyPath: f.1] = Double(i + 1) / 100 }
        let nd = try JSONSerialization.jsonObject(with: enc.encode(named)) as! [String: Double]
        check(nd.count == VZAdjust.fields.count && VZAdjust.fields.enumerated().allSatisfy { abs((nd[$0.element.0] ?? -1) - Double($0.offset + 1) / 100) < 1e-9 }, "every Adjust value is saved under its listed name")
        check(try dec.decode(VZAdjust.self, from: enc.encode(named)) == named, "Adjust round-trips")
        var shaped = VZShape(); for (i, f) in VZShape.fields.enumerated() { shaped[keyPath: f.1] = Double(i + 1) / 100 }
        let sd = try JSONSerialization.jsonObject(with: enc.encode(shaped)) as! [String: Double]
        check(sd.count == VZShape.fields.count && VZShape.fields.enumerated().allSatisfy { abs((sd[$0.element.0] ?? -1) - Double($0.offset + 1) / 100) < 1e-9 }, "every shape value is saved under its listed name")
        check(try dec.decode(VZShape.self, from: enc.encode(shaped)) == shaped, "shape round-trips")

        // --- a filter on the background only ---
        var bg = VZClipFX(); bg.backdrop.kind = "filter"; bg.backdrop.filter = "noir"; bg.backdrop.filterAmount = 0.6
        check(!bg.isIdentity && bg.needsAnalysis && bg.needsPerson && !bg.needsFace && !bg.needsBody, "a background filter needs the people found, nothing else")
        check(try dec.decode(VZClipFX.self, from: enc.encode(bg)) == bg, "a background filter round-trips")
        if let old = try? dec.decode(VZClipFX.self, from: Data(#"{"backdrop":{"kind":"blur","blur":0.3}}"#.utf8)) {
            check(old.backdrop.kind == "blur" && old.backdrop.filter == "mono" && old.backdrop.filterAmount == 1, "a backdrop saved before filters existed opens")
        } else { check(false, "older backdrop decodes") }

        // --- a blur that can be barely there ---
        do {
            // (On the first scale the lowest setting was already 2 px + a little: plainly blurred.)
            var fine = VZBackdrop(); fine.kind = "blur"
            check(fine.blurCurve == 2 && fine.blur == 0.5, "a new background blur is on the fine scale")
            let side = 1920.0
            fine.blur = 0.01
            check(fine.blurSigma(side: side) < 0.05, "the very bottom of the slider is no blur to speak of")
            fine.blur = 0.12
            let barely = fine.blurSigma(side: side)
            check(barely > 0.5 && barely < 1.5, "Barely is about a pixel of blur on a 1080p frame (\(barely))")
            var before = 0.0, rising = true
            for step in 1...100 { fine.blur = Double(step) / 100; let r = fine.blurSigma(side: side); if r <= before { rising = false }; before = r }
            check(rising, "more slider is always more blur")
            fine.blur = 1
            var first = VZBackdrop(); first.kind = "blur"; first.blurCurve = 1; first.blur = 1
            check(abs(fine.blurSigma(side: side) - side * 0.05) < 0.001 && fine.blurSigma(side: side) >= first.blurSigma(side: side) - 3,
                  "the top of the fine scale is as blurred as the first scale's top")
            fine.blur = 0.3
            check(abs(fine.blurSigma(side: 3840) / fine.blurSigma(side: 960) - 4) < 0.001, "the blur is a part of the picture's size: preview and export look alike")
            // half the slider's travel is spent below a fifth of the strongest blur
            fine.blur = 0.5
            check(fine.blurSigma(side: side) < 0.25 * side * 0.05, "half-way is well under half the strongest blur: the travel is spent on the gentle end")
            // older documents keep the look they were saved with
            if let old = try? dec.decode(VZClipFX.self, from: Data(#"{"backdrop":{"kind":"blur","blur":0.3}}"#.utf8)) {
                check(old.backdrop.blurCurve == 1 && abs(old.backdrop.blurSigma(side: side) - (2 + 0.3 * 0.045 * side)) < 0.001,
                      "a blur saved on the first scale looks as it did")
                let again = try? dec.decode(VZClipFX.self, from: enc.encode(old))
                check(again == old, "…and stays on it through a save")
            } else { check(false, "older blur decodes") }
            if let off = try? dec.decode(VZClipFX.self, from: Data(#"{"backdrop":{"kind":"none","blur":0.5}}"#.utf8)) {
                check(off.backdrop.blurCurve == 2, "a clip that had no blur starts on the fine scale")
            } else { check(false, "a backdrop that is off decodes") }
            var kept = VZClipFX(); kept.backdrop.kind = "blur"; kept.backdrop.blur = 0.07
            check((try? dec.decode(VZClipFX.self, from: enc.encode(kept))) == kept, "a fine blur round-trips")
            check(VZBackdrop.blurSteps.first?.name == "Barely" && VZBackdrop.blurSteps.map(\.blur) == VZBackdrop.blurSteps.map(\.blur).sorted(),
                  "the named steps run from Barely upward")
        }

        // --- the face and body sliders that were asked for ---
        let face = Dictionary(uniqueKeysWithValues: VZShape.face.map { ($0.id, $0) })
        let body = Dictionary(uniqueKeysWithValues: VZShape.body.map { ($0.id, $0) })
        check(face.count == VZShape.face.count && body.count == VZShape.body.count, "no slider is listed twice")
        for id in ["eyes", "nose", "lips"] {
            let k = face[id]
            check(k?.range == -1...1 && k?.low == "smaller" && k?.high == "bigger", "\(id): one slider, smaller to the left and bigger to the right")
        }
        for id in ["arms", "neck", "ankles"] {
            let k = body[id]
            check(k != nil && k?.high == "slimmer" && (k?.range.upperBound ?? 0) == 1, "\(id) can be made slimmer")
        }
        var slimmed = VZShape(); slimmed[keyPath: body["ankles"]!.keyPath] = 0.5
        check(slimmed.ankles == 0.5 && slimmed.hasBody && !slimmed.hasFace, "the ankles slider moves the ankles value")
        var necked = VZClipFX(); necked.shape.neck = 0.4
        check(necked.needsBody && necked.needsFace, "a slimmer neck asks for the body and the chin")
        var nosed = VZClipFX(); nosed.shape.nose = -0.5
        check(nosed.needsFace && !nosed.needsBody, "a nose change asks for the face, not the body")
        check((VZShape.face + VZShape.body).allSatisfy { !$0.high.isEmpty }, "every shape slider says which way is which")

        // --- tags: every used source's, joined, case-blind, in order ---
        check(VZNotes.tags(of: q) == ["beach", "Ana", "2026"], "tags are the used sources' union: \(VZNotes.tags(of: q))")
        check(VZNotes.origins(of: q) == ["People/Ana/a.mov", "People/Ana/b.mov"], "origins in timeline order")
        check(VZNotes.folderRel(of: q) == "People/Ana", "the folder the videos came from")
        check(VZNotes.extraTags(of: q) == ["edited"], "tags added by hand")
        var one = q; one.tracks.main.removeFirst()
        check(VZNotes.tags(of: one) == ["ana", "2026"], "a clip taken off the timeline takes its tags with it")
        check(VideozaLink.union([["a", "B"], ["b", " c ", ""], ["A"]]) == ["a", "B", "c"], "union trims, drops empties, ignores case")
        // undo/redo never touches the notes: they are outside the editable state
        var edited = q; edited.editableState = p.editableState
        check(edited.extra == q.extra, "restoring an edit state leaves the notes alone")

        // --- which source each handed-over item became ---
        func item(_ name: String, _ tags: [String]) -> VideozaLink.Item {
            VideozaLink.Item(name: name, rel: "F/" + name, file: nil, size: 1, created: nil, modified: nil, tags: tags)
        }
        func source(_ id: String, _ path: String, _ name: String) -> VEMediaSource {
            VEMediaSource(id: id, kind: .video, path: path, identity: VEIdentity(size: 1, mtime: Date(timeIntervalSince1970: 0), hash: id), duration: 1, width: 1, height: 1, originalName: name)
        }
        let three = [item("a.mov", ["x"]), item("b.mov", ["y"]), item("c.mov", ["z"])]
        let lib = [source("A", "drive://F/a.mov", "a.mov"), source("B", "drive://F/b.mov", "b.mov"), source("C", "drive://F/c.mov", "c.mov")]
        var got = VZNotes.sources(for: three, refs: ["drive://F/a.mov", "drive://F/b.mov", "drive://F/c.mov"], names: ["a.mov", "b.mov", "c.mov"], media: lib, timeline: ["A", "B", "C"])
        check(got["A"]?.tags == ["x"] && got["B"]?.tags == ["y"] && got["C"]?.origin == "F/c.mov", "one clip per item: matched in order")
        // two items that are the same bytes become one source: it keeps both items' tags
        got = VZNotes.sources(for: [item("a.mov", ["x"]), item("copy of a.mov", ["Y", "x"])], refs: ["drive://F/a.mov", "drive://F/copy of a.mov"],
                              names: ["a.mov", "copy of a.mov"], media: [lib[0]], timeline: ["A", "A"])
        check(got.count == 1 && got["A"]?.tags == ["x", "Y"] && got["A"]?.origin == "F/a.mov", "identical items share a source and its tags are joined")
        // an item was skipped (or one was a sound): no order to go by — by the file it became, else by name
        got = VZNotes.sources(for: three, refs: ["drive://F/a.mov", nil, "media/c.mov"], names: ["a.mov", "b.mov", "c.mov"],
                              media: [lib[0], source("C2", "media/c.mov", "c.mov")], timeline: ["A", "C2"])
        check(got["A"]?.tags == ["x"] && got["C2"]?.tags == ["z"] && got.count == 2, "with an item missing, matched by file, and nothing guessed for the missing one")
        got = VZNotes.sources(for: [item("b.mov", ["y"])], refs: [nil], names: ["b.mov"], media: [source("B9", "media/b.mov", "b.mov")], timeline: [])
        check(got["B9"]?.tags == ["y"], "a copied item is matched by its name")

        // --- overlay timing ---
        var ov = VZOverlay(kind: .text); ov.start = 1_000_000; ov.duration = 3_000_000; ov.opacity = 0.8
        check(ov.opacity(at: 999_999) == 0 && ov.opacity(at: 4_000_000) == 0, "nothing outside its time")
        check(abs(ov.opacity(at: 2_500_000) - 0.8) < 1e-9, "its own opacity in the middle")
        check(ov.opacity(at: 1_000_000) == 0 && ov.opacity(at: 1_175_000) > 0.39 && ov.opacity(at: 1_175_000) < 0.41, "fades in")
        check(ov.opacity(at: 3_825_000) > 0.39 && ov.opacity(at: 3_825_000) < 0.41, "fades out")
        ov.animIn = "none"; ov.animOut = "none"
        check(abs(ov.opacity(at: 1_000_000) - 0.8) < 1e-9, "no fade when turned off")
        ov.animIn = "pop"
        check(ov.motion(at: 1_000_000).scale < 0.61 && ov.motion(at: 2_000_000).scale == 1, "pop grows to full size")
        ov.animOut = "slide"
        check(ov.motion(at: 3_999_000).dy < -0.11, "slide leaves downward")
        var short = VZOverlay(kind: .text); short.start = 0; short.duration = 300_000
        check(short.opacity(at: 150_000) > 0.99, "a short overlay still reaches full strength")

        // --- rows of the strip under the timeline ---
        func strip(_ id: String, _ from: Int, _ to: Int) -> VZOverlay {
            var o = VZOverlay(kind: .text); o.id = id; o.start = VETime(from) * VETimeUtil.second; o.duration = VETime(to - from) * VETimeUtil.second
            return o
        }
        var placed = VZOverlay.rows([strip("a", 0, 3), strip("b", 3, 6), strip("c", 6, 9), strip("d", 9, 12)])
        check(Set(placed.values) == [0], "overlays one after another share one row")
        placed = VZOverlay.rows([strip("a", 0, 5), strip("b", 1, 4), strip("c", 2, 3), strip("d", 6, 8)])
        check(placed["a"] == 0 && placed["b"] == 1 && placed["c"] == 2 && placed["d"] == 0, "overlapping ones get rows of their own; a later one reuses a free row")
        let many = (0..<7).map { strip("o\($0)", 0, 5) }
        placed = VZOverlay.rows(many)
        check(placed.count == 7 && (placed.values.max() ?? 9) == 3, "never more than four rows, however many overlap")
        let busy = [strip("a", 0, 4), strip("b", 2, 6), strip("c", 4, 8), strip("d", 5, 9), strip("e", 8, 10)]
        placed = VZOverlay.rows(busy)
        var clash = false
        for x in busy { for y in busy where x.id < y.id && placed[x.id] == placed[y.id] && x.start < y.end && y.start < x.end { clash = true } }
        check(!clash, "no two on a row are on screen at once (while rows last)")
        check(VZOverlay.rows([]).isEmpty, "no overlays, no rows")

        // --- what the preview can show without rebuilding (VZLive) ---
        do {
            var base = VEProject(name: "Live")
            var one = VEClip(mediaId: "m1", kind: .video, sourceRange: VERange(start: 0, duration: 4 * VETimeUtil.second))
            one.id = "one"
            var two = VEClip(mediaId: "m1", kind: .video, sourceRange: VERange(start: 0, duration: 2 * VETimeUtil.second))
            two.id = "two"
            base.tracks.main = [one, two]
            var looked = base
            var shaped = VZClipFX(); shaped.shape.waist = 0.4; shaped.adjust.contrast = 0.2
            looked.tracks.main[0].fx = shaped
            looked.tracks.main[0].opacity = 0.5
            looked.tracks.main[1].transform.scale = 1.7
            looked.tracks.main[1].filter = VEFilter(id: "mono", intensity: 0.8)
            looked.tracks.vzOverlays = [VZOverlay(kind: .text)]
            looked.name = "Renamed"
            check(looked != base && looked.vzStructure == base.vzStructure, "a retouch, a filter, a move, a sticker and a name are looks: nothing to rebuild")
            check(looked.vzLooks["one"]?.fx == shaped && looked.vzLooks["one"]?.opacity == 0.5 && looked.vzLooks["two"]?.transform.scale == 1.7
                  && looked.vzLooks["two"]?.filter?.id == "mono", "the looks published are the document's")
            var nothing = base; nothing.tracks.main[0].fx = VZClipFX()
            check(nothing.vzLooks["one"]?.fx == nil, "effects that do nothing are no effects")
            var cut = base; cut.tracks.main[0].sourceRange.duration = 3 * VETimeUtil.second
            check(cut.vzStructure != base.vzStructure, "a trim is structure")
            var back = base; back.tracks.main[0].reversed = true
            check(back.vzStructure != base.vzStructure, "a clip turned round is structure (it plays from another file)")
            check(base.reversedSources.isEmpty && back.reversedSources == [base.tracks.main[0].mediaId], "the videos that need a reversed copy are those of reversed clips")
            var both = back; both.tracks.main[1].reversed = true; both.tracks.main[1].mediaId = both.tracks.main[0].mediaId
            check(both.reversedSources.count == 1, "…each once, however many clips play it backwards")
            do {
                // where in the video a clip is, playing backwards
                var c = base.tracks.main[0]
                c.sourceRange = VERange(start: 2 * VETimeUtil.second, duration: 4 * VETimeUtil.second)
                c.speed.rate = 1
                check(c.sourceTime(atOffset: 0) == 2 * VETimeUtil.second && c.sourceTime(atOffset: VETimeUtil.second) == 3 * VETimeUtil.second, "forwards, a clip starts at the start of its range")
                c.reversed = true
                check(c.sourceTime(atOffset: 0) == 6 * VETimeUtil.second && c.sourceTime(atOffset: VETimeUtil.second) == 5 * VETimeUtil.second
                      && c.sourceTime(atOffset: 4 * VETimeUtil.second) == 2 * VETimeUtil.second, "backwards, it starts at the end of its range and runs to the start")
                c.speed.rate = 2
                check(c.sourceTime(atOffset: VETimeUtil.second) == 4 * VETimeUtil.second, "…twice as fast at double speed")
                let again = try? dec.decode(VEClip.self, from: enc.encode(c))
                check(again?.reversed == true, "a reversed clip round-trips")
            }
            var fast = base; fast.tracks.main[1].speed.rate = 2
            check(fast.vzStructure != base.vzStructure, "a change of speed is structure")
            var loud = base; loud.tracks.main[0].volume = 0.3
            check(loud.vzStructure != base.vzStructure, "a change of volume is structure (the sound mix is built)")
            var fewer = base; fewer.tracks.main.removeLast()
            check(fewer.vzStructure != base.vzStructure, "a clip taken out is structure")
            var wide = base; wide.settings.frameRate = base.settings.frameRate == 60 ? 30 : 60
            check(wide.vzStructure != base.vzStructure, "the frame rate is structure")
            var blurred = base; blurred.tracks.main[0].background.kind = "blur"
            check(blurred.vzStructure == base.vzStructure && blurred.vzLooks["one"]?.background?.kind == "blur", "a blurred background is a look")
            var pic = base; pic.tracks.main[0].background.kind = "image"
            check(pic.vzStructure != base.vzStructure && pic.vzLooks["one"]?.background == nil, "a background picture is built, not a look")
            check(VZBuildKey(structure: base.vzStructure, proxies: false, size: CGSize(width: 10, height: 10))
                  != VZBuildKey(structure: base.vzStructure, proxies: true, size: CGSize(width: 10, height: 10)), "proxies on or off is a rebuild")
        }

        // --- the camera, turned ---
        do {
            let w = 1920.0, h = 1080.0
            let still = VZCamera()
            let q0 = still.corners(width: w, height: h)
            check(abs(q0[0].x + 960) < 1e-6 && abs(q0[0].y - 540) < 1e-6 && abs(q0[2].x - 960) < 1e-6 && abs(q0[2].y + 540) < 1e-6, "no turn: the corners stay where they are")
            check(abs(VZCamera.cover(q0, width: w, height: h) - 1) < 1e-9 && abs(still.scale(width: w, height: h) - 1) < 1e-9, "no turn: nothing is enlarged")
            var up = VZCamera(); up.tilt = 12
            let q1 = up.corners(width: w, height: h)
            // Looking further up: the whole picture slides down the frame, and its top — now nearer the middle
            // of the view — is drawn smaller than its bottom.
            check(abs(q1[1].x - q1[0].x) < abs(q1[2].x - q1[3].x), "tilting up draws the picture's top narrower than its bottom")
            check(q1[0].y > 0 && q1[3].y < 0, "…and keeps its middle in the middle")
            check(abs(q1[0].x + q1[1].x) < 1e-6, "a tilt alone keeps left and right alike")
            let k1 = VZCamera.cover(q1, width: w, height: h)
            check(k1 > 0.6 && k1 < 1, "a tilted picture no longer quite covers its frame")
            let s1 = up.scale(width: w, height: h)
            // Enlarged by that much, the frame's four corners are inside the picture again.
            let grown = q1.map { CGPoint(x: $0.x * s1, y: $0.y * s1) }
            check(VZCamera.cover(grown, width: w, height: h) > 0.999, "enlarged by `scale`, it covers the frame again")
            var down = VZCamera(); down.tilt = -12
            let q2 = down.corners(width: w, height: h)
            check(abs(q2[0].y + q1[3].y) < 1e-6 && abs(q2[0].x - q1[3].x) < 1e-6, "tilting down is tilting up, upside down")
            var right = VZCamera(); right.pan = 10
            let q3 = right.corners(width: w, height: h)
            check(abs(q3[0].y - q3[3].y) > abs(q3[1].y - q3[2].y), "panning right draws the picture's left side taller than its right")
            check(abs(q3[0].y + q3[3].y) < 1e-6, "a pan alone keeps top and bottom alike")
            var rolled = VZCamera(); rolled.roll = 90
            let q4 = rolled.corners(width: 1000, height: 1000)
            check(abs(q4[0].x - 500) < 1e-6 && abs(q4[0].y - 500) < 1e-6, "a quarter roll clockwise takes the top left corner to the top right")
            var tight = VZCamera(); tight.zoom = 0.5
            check(abs(tight.scale(width: w, height: h) - 1.5) < 1e-9 && !tight.isOff, "zoom alone enlarges by itself")
            var all = VZCamera(); all.tilt = 25; all.pan = -25; all.roll = 20
            let ka = VZCamera.cover(all.corners(width: w, height: h), width: w, height: h)
            check(ka > 0.25 && ka < 0.9, "the furthest turn still leaves a good part of the frame to fill")
            check(try dec.decode(VZCamera.self, from: enc.encode(all)) == all, "the camera round-trips")
            check(try dec.decode(VZCamera.self, from: Data("{\"tilt\": 4}".utf8)).tilt == 4, "a camera with only a tilt opens")
        }

        // --- something painted out ---
        do {
            var r = VZEraseRegion(); r.x = 0.2; r.y = 0.3
            check(r.center(at: 5_000_000).x == 0.2 && r.center(at: 0).y == 0.3, "without a track a region stays put")
            r.track = [VZTrackPoint(t: 1_000_000, x: 0.2, y: 0.3), VZTrackPoint(t: 2_000_000, x: 0.4, y: 0.5), VZTrackPoint(t: 4_000_000, x: 0.8, y: 0.5)]
            check(r.center(at: 0).x == 0.2 && r.center(at: 9_000_000).x == 0.8, "a track is held at its ends")
            check(abs(r.center(at: 1_500_000).x - 0.3) < 1e-9 && abs(r.center(at: 1_500_000).y - 0.4) < 1e-9, "…and followed between its points")
            check(abs(r.center(at: 3_000_000).x - 0.6) < 1e-9, "…whatever their spacing")
            check(abs(r.anchor.x - (0.2 + 0.4 + 0.8) / 3) < 1e-9 && VZEraseRegion().anchor.x == 0.5, "a followed region's side is chosen from the middle of where it goes")
            var edge = VZEraseRegion(); edge.w = 0.2; edge.h = 0.2
            check(edge.direction(centerX: 0.12, centerY: 0.5).dx == 1, "hard against the left edge, the fill comes from the right")
            check(edge.direction(centerX: 0.9, centerY: 0.5).dx == -1, "…against the right edge, from the left")
            check(edge.direction(centerX: 0.5, centerY: 0.95).dy == -1, "…at the foot, from above")
            edge.from = "down"
            check(edge.direction(centerX: 0.1, centerY: 0.1).dy == 1 && edge.direction(centerX: 0.1, centerY: 0.1).dx == 0, "a side that is asked for is used")
            var fx = VZClipFX(); fx.erase = [r]; fx.camera.tilt = 3
            let back = try dec.decode(VZClipFX.self, from: enc.encode(fx))
            check(back == fx && back.erase.first?.track.count == 3 && !fx.isIdentity, "regions, their tracks and the camera round-trip with the clip")
            check(!fx.needsAnalysis, "neither needs a frame looked at")
            check(try dec.decode(VZClipFX.self, from: Data("{}".utf8)).erase.isEmpty, "an older clip has nothing painted out")
        }

        // --- more body, makeup and hair ---
        do {
            var s = VZShape(); s.thighs = 0.4
            check(s.hasBody && s.hasExtra && !s.hasFace, "thighs are a body value of Videoza's own")
            var j = VZShape(); j.jaw = 0.3
            check(j.hasFace && j.hasExtra && !j.hasBody, "a slimmer face is a face value")
            check(Set(VZShape.fields.map(\.0)).count == VZShape.fields.count && VZShape.fields.count == 25, "every shape value has one name")
            check(Set(VZShape.body.map(\.id)).count == VZShape.body.count && Set(VZShape.face.map(\.id)).count == VZShape.face.count, "every slider has its own id")
            for p in VZShape.presets { for name in p.values.keys { check(VZShape.fields.contains { $0.0 == name }, "preset \(p.id) names a real value (\(name))") } }
            var faced = VZShape(); faced.eyes = 0.5; faced.slim = 0.9
            let hour = faced.applying(VZShape.presets.first { $0.id == "hourglass" }!)
            check(hour.eyes == 0.5 && hour.slim == 0 && hour.waist == 0.55 && hour.hips == -0.3, "a body preset replaces the body and keeps the face")
            check(faced.applying(VZShape.presets[0]).hasBody == false, "\"As shot\" clears the body")
            check(abs(faced.applying(VZShape.presets.first { $0.id == "slim" }!, strength: 0.5).waist - 0.15) < 1e-9, "a preset at half strength is half")
            var m = VZMakeup(); m.highlight = 0.4
            check(!m.isZero && m.classicIsZero && !m.extraIsZero, "highlighter alone is makeup")
            check(try dec.decode(VZMakeup.self, from: enc.encode(m)) == m, "the new makeup round-trips")
            check(VZMakeup.looks.count >= 12 && Set(VZMakeup.looks.map(\.id)).count == VZMakeup.looks.count, "looks have their own ids")
            var k = VZSkin(); k.streak = 0.5; k.shine = 0.2; k.underEye = 0.3
            let kBack = try dec.decode(VZSkin.self, from: enc.encode(k))
            check(!k.isZero && k.touchesHair && kBack == k, "hair highlights, shine and under-eye round-trip")
            var hairOnly = VZClipFX(); hairOnly.skin.shine = 0.5
            check(hairOnly.needsFace && hairOnly.needsPerson, "hair shine needs the face and the person found")
        }

        // --- sound that starts again, and the export's guess ---
        do {
            var a = VEAudioClip(mediaId: "m", sourceRange: VERange(start: 0, duration: VETimeUtil.second), timelineStart: 0)
            check(!a.loops, "a sound plays once unless told")
            a.loops = true
            let again = try dec.decode(VEAudioClip.self, from: enc.encode(a))
            check(again.loops && again == a, "a looping sound round-trips")
            a.loops = false
            check(a.extra["loop"] == nil, "…and leaves nothing behind when turned off")
            let plain = VZExportGuess.seconds(video: 60, width: 1920, height: 1080, frameRate: 30, retouched: false, hdr: false, measured: nil)
            let shaped = VZExportGuess.seconds(video: 60, width: 1920, height: 1080, frameRate: 30, retouched: true, hdr: false, measured: nil)
            let big = VZExportGuess.seconds(video: 60, width: 3840, height: 2160, frameRate: 60, retouched: false, hdr: false, measured: nil)
            check(plain > 10 && plain < 60 && shaped > plain * 2 && big > plain * 7, "the guess grows with a retouch, with size and with frame rate")
            check(abs(VZExportGuess.seconds(video: 10, width: 1000, height: 1000, frameRate: 30, retouched: true, hdr: true, measured: 30) - 12) < 1e-9, "a measured pace is what is used")
            check(VZExportGuess.words(4) == "a few seconds" && VZExportGuess.words(42) == "about 40 seconds" && VZExportGuess.words(200) == "about 3 minutes"
                  && VZExportGuess.words(60 * 47) == "about 45 minutes", "the time is said the way a person would")
        }

        // --- the hand-off, as files ---
        let item = VideozaLink.Item(name: "a.mov", rel: "People/Ana/a.mov", file: nil, size: 123, created: Date(timeIntervalSince1970: 1_700_000_000),
                                    modified: Date(timeIntervalSince1970: 1_700_000_100), tags: ["beach", "Ana"])
        let h = VideozaLink.Handoff(id: VideozaLink.newID(), sent: Date(timeIntervalSince1970: 1_800_000_000), mode: "reference", marker: "MARK",
                                    folderRel: "People/Ana", items: [item])
        try VideozaLink.send(h)
        check(VideozaLink.handoff(h.id) == h, "a hand-off reads back as written")
        check(VideozaLink.waitingHandoffs().map(\.id) == [h.id], "a hand-off waits in the shared folder")
        VideozaLink.finish(inbox: h.id)
        check(VideozaLink.handoff(h.id) == nil && VideozaLink.waitingHandoffs().isEmpty, "a hand-off taken in is gone")
        let res = VideozaLink.Result(id: VideozaLink.newID(), made: Date(timeIntervalSince1970: 1_800_000_500), name: "Out.mp4",
                                     drivePath: "Videoza/Exports/Out.mp4", marker: "MARK", file: nil, cover: "cover.jpg",
                                     tags: ["beach", "Ana", "edited"], sources: ["People/Ana/a.mov"], folderRel: "People/Ana")
        try VideozaLink.send(res)
        check(VideozaLink.result(res.id) == res, "a result reads back as written")
        check(VideozaLink.waitingResults().count == 1, "a result waits for Photo Browser")
        VideozaLink.finish(outbox: res.id)
        check(VideozaLink.waitingResults().isEmpty, "a filed result is gone")
        check(VideozaLink.inbox("../etc") == nil && VideozaLink.outbox("a/b") == nil && VideozaLink.inbox("") == nil, "an id can't step out of the folder")
        // addresses
        let u = VideozaLink.handoffURL(h.id)!
        check(VideozaLink.id(in: u, scheme: "videoza", host: "handoff") == h.id, "the hand-off address carries its id")
        let b = VideozaLink.receiveURL(res.id)!
        check(VideozaLink.id(in: b, scheme: "photobrowser", host: "videoza", path: "/receive") == res.id, "the receive address carries its id")
        check(VideozaLink.id(in: URL(string: "photobrowser://share")!, scheme: "photobrowser", host: "videoza", path: "/receive") == nil, "the Share Extension's address isn't taken for it")
        check(VideozaLink.id(in: b, scheme: "videoza", host: "handoff") == nil, "one app's address isn't the other's")
        // the marker and state
        let root = testContainer.appendingPathComponent("drive")
        check(VideozaLink.marker(atRoot: root) == nil, "no marker in a folder Videoza hasn't used")
        try VideozaLink.write(VideozaLink.Marker(id: "MARK"), to: root.appendingPathComponent(VideozaLink.markerRel))
        check(VideozaLink.marker(atRoot: root) == "MARK", "the marker reads back")
        VideozaLink.noteState(VideozaLink.State(marker: "MARK", rootName: "drive", at: Date(timeIntervalSince1970: 1_800_000_000)), of: "videoza")
        check(VideozaLink.state(of: "videoza")?.marker == "MARK" && VideozaLink.state(of: "photobrowser") == nil, "each app's state is its own")

        try? FileManager.default.removeItem(at: testContainer)
        print("\(passed) passed, \(failed) failed")
        if failed > 0 { exit(1) }
    }
}
