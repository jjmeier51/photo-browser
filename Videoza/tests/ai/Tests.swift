import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

nonisolated(unsafe) var passed = 0
nonisolated(unsafe) var failed = 0
nonisolated func check(_ ok: Bool, _ what: String) {
    if ok { passed += 1 } else { failed += 1; print("FAILED: \(what)") }
}

/// Astria, as written by the test: each request is answered by the next answer in the list.
nonisolated final class Mock: VZAITransport, @unchecked Sendable {
    enum Answer { case http(Int, String, [String: String]); case fail(Int) }
    private let lock = NSLock()
    private var answers: [Answer] = []
    private(set) var requests: [URLRequest] = []
    func then(_ status: Int, _ body: String, headers: [String: String] = [:]) { lock.lock(); answers.append(.http(status, body, headers)); lock.unlock() }
    func thenFail(_ code: Int) { lock.lock(); answers.append(.fail(code)); lock.unlock() }
    var last: URLRequest? { lock.lock(); defer { lock.unlock() }; return requests.last }
    var count: Int { lock.lock(); defer { lock.unlock() }; return requests.count }
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        lock.lock()
        requests.append(request)
        let answer = answers.isEmpty ? Answer.http(500, "no answer written", [:]) : answers.removeFirst()
        lock.unlock()
        switch answer {
        case .http(let status, let body, let headers):
            return (Data(body.utf8), HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: headers)!)
        case .fail(let code):
            throw NSError(domain: NSURLErrorDomain, code: code)
        }
    }
}

@main
struct AITests {
    static func main() async {
        let catalogData = (try? Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments.dropFirst().first ?? "catalog.json"))) ?? Data()

        // --- the catalog, from Astria's own list ---
        guard let catalog = VZAICatalog.parse(catalogData) else { print("the catalog copy couldn't be read"); exit(1) }
        check(catalog.defaultTuneID == 6068121, "the default tune is read from the list")
        check(catalog.ttl == 86400, "…and how long the list may be kept")
        for id in VZAI.featured { check(catalog.family(id) != nil, "\(id) is in Astria's list") }
        check(catalog.ordered.prefix(6).map(\.id) == VZAI.featured, "the featured families come first, in the owner's order")
        check(catalog.ordered.count == catalog.families.count && catalog.ordered.count > 6, "every other family is listed after them")
        let s26 = catalog.family("seedance26")!
        check(s26.resolutions == ["720p", "1080p", "4k"] && s26.defaultResolution == "720p", "Seedance 2.6: 720p, 1080p, 4k")
        check(s26.maxReferenceVideos == 10 && s26.maxReferenceAudios == 10 && s26.referenceVideosMaxTotal == 30, "Seedance 2.6: ten videos, ten sounds, 30 s of video in all")
        check(s26.supportsLastFrame && s26.exclusiveMediaModes && !s26.needsInputVideo && !s26.isEdit, "Seedance 2.6: last frame, one mode at a time, needs no video")
        let e25 = catalog.family("seedance25_edit")!
        check(e25.isEdit && e25.inputVideoMin == 4 && e25.inputVideoMax == 30 && e25.maxReferenceVideos == 1 && e25.aspectRatios == nil, "Seedance 2.5 Edit: one clip of 4–30 s, no shape of its own")
        check(catalog.family("seedance25_draft")!.resolutions.isEmpty, "Seedance 2.5 Draft takes no size")
        check(catalog.family("wan30_edit")!.inputVideoMax == 15 && catalog.family("wan30_edit")!.inputVideoMin == nil, "WAN 3.0 Edit: up to 15 s, no least length given")
        check(catalog.family("kling40_edit")!.resolutions.contains("4k"), "Kling 4.0 Edit makes 4k")
        check(catalog.imageModel("seedream5.5")?.tuneID == 6000082, "Seedream 5.5 is an image model with its own tune")
        check(VZAICatalog.parse(Data("{}".utf8)) == nil && VZAICatalog.parse(Data("nonsense".utf8)) == nil, "something that isn't the list is not a catalog")
        check(VZAICatalog.builtIn.family("seedance26")?.resolutions == s26.resolutions && VZAICatalog.builtIn.defaultTuneID == nil && !VZAICatalog.builtIn.live,
              "the list built in matches the live one, and carries no tune")
        for f in VZAICatalog.builtIn.families {
            let real = catalog.family(f.id)
            check(real?.needsInputVideo == f.needsInputVideo && real?.resolutions == f.resolutions && real?.inputVideoMax == f.inputVideoMax
                  && real?.inputVideoMin == f.inputVideoMin && real?.aspectRatios == f.aspectRatios && real?.exclusiveMediaModes == f.exclusiveMediaModes
                  && real?.maxReferenceVideos == f.maxReferenceVideos && real?.supportsLastFrame == f.supportsLastFrame, "built-in \(f.id) agrees with Astria's list")
        }
        check(e25.capabilities.contains("4–30 s") && s26.capabilities.contains("first and last frame"), "a family's abilities are said in words")
        do {
            let enc = JSONEncoder(), dec = JSONDecoder()
            check((try? dec.decode(VZAICatalog.self, from: enc.encode(catalog))) == catalog, "the catalog is kept and read back unchanged")
        }

        // --- a request's form ---
        var edit = VZAIRequest()
        edit.action = .edit; edit.family = "seedance25_edit"; edit.resolution = "1080p"; edit.seed = 424242
        edit.instructions = ["Make it snow"]; edit.prompt = VZAIPrompt.edit(edit.instructions)
        edit.videos = [VZAIAsset(file: "source.mp4", mime: "video/mp4", seconds: 6, bytes: 9_000_000, signedID: "signed-video")]
        check(edit.problems(for: e25).isEmpty, "a 6 s clip and words is a request Seedance 2.5 Edit takes")
        let form = edit.videoFields(for: e25)
        func value(_ name: String, in f: [(name: String, value: String)]) -> String? { f.first { $0.name == name }?.value }
        check(value("prompt[video_model]", in: form) == "seedance25_edit" && value("prompt[video_resolution]", in: form) == "1080p", "the family and the size are named")
        check(value("prompt[video_prompt]", in: form) == edit.prompt && value("prompt[video_references][]", in: form) == "signed-video", "the words and the video's id go in")
        check(value("prompt[num_images]", in: form) == "1" && value("prompt[seed]", in: form) == "424242", "one video is asked for, with this request's own seed")
        check(value("prompt[video_duration]", in: form) == nil && value("prompt[aspect_ratio]", in: form) == nil, "an edit leaves its length and shape to the source")
        check(value("prompt[video_audio]", in: form) == "false" && value("prompt[generate_audio]", in: form) == "false", "no new sound is asked for, under both names")
        check(value("prompt[text]", in: form) == nil && value("prompt[input_image]", in: form) == nil, "no image-stage text and no input image for a video")
        check(!form.contains { $0.value.hasPrefix("@") || $0.value.hasPrefix("/") }, "no file is named by a path")
        var draft = edit; draft.family = "seedance25_draft"; draft.resolution = "720p"
        check(value("prompt[video_resolution]", in: draft.videoFields(for: catalog.family("seedance25_draft")!)) == nil, "no size is sent to a family that takes none")
        var shaped = edit; shaped.aspect = "9:16"
        check(value("prompt[aspect_ratio]", in: shaped.videoFields(for: e25)) == nil && value("prompt[aspect_ratio]", in: shaped.videoFields(for: s26)) == "9:16",
              "a shape goes only to a family that has shapes")
        var timed = edit; timed.family = "seedance26"; timed.duration = 8; timed.generateAudio = true; timed.expand = true
        let tf = timed.videoFields(for: s26)
        check(value("prompt[video_duration]", in: tf) == "8" && value("prompt[video_audio]", in: tf) == "true" && value("prompt[prompt_expansion]", in: tf) == "true",
              "a length, new sound and Astria's own expansion are sent when asked for")
        // problems
        var short = edit; short.videos[0].seconds = 2.5
        check(short.problems(for: e25).contains { $0.contains("at least 4 s") }, "a clip under the family's least length is turned down here, before anything is sent")
        var long = edit; long.videos[0].seconds = 41
        check(long.problems(for: e25).contains { $0.contains("30 s at most") }, "…and one over its most")
        var none = edit; none.videos = []
        check(none.problems(for: e25).contains { $0.contains("needs one") } && none.problems(for: s26).isEmpty, "an edit family needs a clip; Seedance 2.6 doesn't")
        var both = VZAIRequest(); both.family = "seedance26"; both.prompt = "x"
        both.firstFrame = VZAIAsset(file: "a.jpg", mime: "image/jpeg", signedID: "f"); both.videos = edit.videos
        check(both.problems(for: s26).contains { $0.contains("not both") }, "frames and references are one or the other on Seedance 2.6")
        check(both.problems(for: e25).filter { $0.contains("not both") }.isEmpty, "…but not on an edit family, which has no such rule")
        var many = VZAIRequest(); many.family = "seedance26"; many.prompt = "x"
        many.videos = (0..<4).map { _ in VZAIAsset(file: "v.mp4", mime: "video/mp4", seconds: 9, signedID: "v") }
        check(many.problems(for: s26).contains { $0.contains("30 s in all") }, "four 9 s videos are over Seedance 2.6's 30 s in all")
        var last = edit; last.lastFrame = VZAIAsset(file: "l.jpg", mime: "image/jpeg", signedID: "l")
        check(last.problems(for: e25).contains { $0.contains("last frame") }, "no last frame for a family that has none")
        var big = edit; big.videos[0].bytes = 150 * 1024 * 1024
        check(big.problems(for: e25).contains { $0.contains("100 MB") }, "a file over Astria's 100 MB is turned down here")
        var wrong = edit; wrong.resolution = "4k"
        check(wrong.problems(for: e25).contains { $0.contains("4k") }, "a size the family doesn't make is turned down here")
        var empty = edit; empty.prompt = "  "
        check(empty.problems(for: e25).contains { $0.contains("words") }, "no words, no request")
        // an image prompt (a frame)
        var frame = VZAIRequest(); frame.action = .frame; frame.prompt = "Remove the lamp post"; frame.seed = 7
        frame.firstFrame = VZAIAsset(file: "frame.jpg", mime: "image/jpeg", signedID: "signed-frame")
        let ff = frame.imageFields(model: catalog.imageModel("seedream5.5")!)
        check(value("prompt[text]", in: ff) == "Remove the lamp post" && value("prompt[input_image]", in: ff) == "signed-frame"
              && value("prompt[resolution]", in: ff) == "2K" && value("prompt[video_model]", in: ff) == nil, "a frame is an image prompt: text, the picture, the model's default size")
        // the body
        let body = String(data: VZAIForm.body(form, boundary: "B"), encoding: .utf8) ?? ""
        check(body.hasPrefix("--B\r\nContent-Disposition: form-data; name=\"prompt[video_model]\"\r\n\r\nseedance25_edit\r\n") && body.hasSuffix("--B--\r\n"),
              "the form is multipart, every part a plain string")
        check(body.contains("name=\"prompt[video_references][]\"\r\n\r\nsigned-video\r\n"), "…the video among them, by its id")

        // --- the words ---
        let snow = VZAIPrompt.edit(["Make it snow."])
        check(snow.hasPrefix("Use @Video1 as the source footage. Make it snow. Introduce realistic natural snowfall"), "\"make it snow\" is placed on @Video1 and filled out")
        check(snow.contains("Preserve everything else exactly") && snow.contains("Do not add other people, text") && snow.contains("Keep the original duration."),
              "…and told what to leave alone")
        let lighter = VZAIPrompt.edit(["Make it snow", "Make the snowfall lighter", "keep everything else exactly the same"])
        check(lighter.contains("Make it snow.") && lighter.contains("Then adjust that result as follows, changing nothing else: Make the snowfall lighter. keep everything else exactly the same."),
              "a follow-up is said after the first instruction, about the original footage")
        check(lighter.components(separatedBy: "@Video1").count == 2, "…which is named once")
        check(VZAIPrompt.edit(["Change the shirt from blue to black"]).contains("Change the shirt from blue to black. Change only what is asked."),
              "an instruction that isn't a common one is placed and left as said")
        check(VZAIPrompt.edit([]).isEmpty && VZAIPrompt.edit(["  "]).isEmpty, "no instruction prepares nothing")
        check(VZAIPrompt.detail(for: "add realistic rain") != nil && VZAIPrompt.detail(for: "make the scene take place at sunset") != nil
              && VZAIPrompt.detail(for: "vintage home movie look") != nil && VZAIPrompt.detail(for: "turn the car blue") == nil, "the common requests are recognised; others aren't pretended to be")
        check(!VZAIPrompt.generate("A fox runs through a field").contains("@Video"), "new footage names no video")
        check(VZAIPrompt.transition("whip", custom: "").contains("whip pan") && VZAIPrompt.transition("whip", custom: "").contains("end exactly on the last frame"),
              "a transition says its move and where it starts and ends")
        check(VZAIPrompt.transition(nil, custom: "dissolve through clouds").hasPrefix("dissolve through clouds."), "a transition of one's own is said as written")
        check(VZAIPrompt.transitions.count == 8, "eight ready-made transitions")
        check(VZAIPrompt.extend(.end, "", hasFootage: true).contains("@Video1") && !VZAIPrompt.extend(.end, "", hasFootage: false).contains("@Video1"),
              "an extension names the clip only when the clip is sent")
        check(VZAIPrompt.extend(.start, "", hasFootage: false).contains("last frame"), "an extension before the start arrives on the clip's first frame")
        check(VZAIPrompt.Recipe.remove.instruction("the parked van") == "Remove the parked van and fill in what was behind it so nothing looks missing"
              && VZAIPrompt.Recipe.allCases.count == 9 && VZAIPrompt.Recipe.sky.instruction(" ").isEmpty, "the object workflows are ways of saying an edit")
        check(VZAIPrompt.animate("The waves roll in", hasLast: true).contains("arrive exactly on the last frame"), "pictures animated to a last frame arrive on it")

        // --- dividing a long stretch ---
        let plain = VZAIPlan.pieces(start: 10, seconds: 70, cuts: [], shortest: 4, longest: 30)
        check(plain.count == 3 && abs(plain.map(\.seconds).reduce(0, +) - 70) < 0.0001 && plain[0].start == 10, "70 s with no cuts is three pieces that add up")
        check(plain.allSatisfy { $0.seconds >= 4 - 0.0001 && $0.seconds <= 30 + 0.0001 }, "…each within the model's limits")
        let natural = VZAIPlan.pieces(start: 0, seconds: 50, cuts: [8, 22.5, 41], shortest: 4, longest: 30)
        check(natural.count == 2 && abs(natural[0].seconds - 22.5) < 0.0001, "a piece ends at the last shot change it can reach")
        let scrap = VZAIPlan.pieces(start: 0, seconds: 32, cuts: [], shortest: 4, longest: 30)
        check(scrap.count == 2 && abs(scrap[0].seconds - 16) < 0.0001, "32 s is two even pieces, not 30 and a scrap")
        check(VZAIPlan.pieces(start: 3, seconds: 12, cuts: [5], shortest: 4, longest: 30) == [VZAIPlan.Piece(start: 3, seconds: 12)], "a stretch the model takes whole isn't divided")
        for total in stride(from: 31.0, through: 200, by: 7.3) {
            let p = VZAIPlan.pieces(start: 0, seconds: total, cuts: [13, 44, 61.5, 90, 133], shortest: 3, longest: 15)
            var at = 0.0, ok = true
            for piece in p { if abs(piece.start - at) > 0.0001 || piece.seconds < 3 - 0.0001 || piece.seconds > 15 + 0.0001 { ok = false }; at += piece.seconds }
            check(ok && abs(at - total) < 0.0001, "\(total) s divides into pieces that join up, each 3–15 s")
        }
        var changes: [(at: Double, by: Double)] = []
        for i in 0..<60 { changes.append((Double(i) / 3, i == 20 ? 0.45 : (i == 41 ? 0.6 : 0.02 + Double(i % 3) * 0.005))) }
        let found = VZAIPlan.cuts(among: changes)
        check(found.count == 2 && abs(found[0] - 20.0 / 3) < 0.001 && abs(found[1] - 41.0 / 3) < 0.001, "two shot changes are found among small movements")
        var pan: [(at: Double, by: Double)] = []
        for i in 0..<60 { pan.append((Double(i) / 3, 0.09 + Double(i % 2) * 0.01)) }
        check(VZAIPlan.cuts(among: pan).isEmpty, "a steady pan is not a cut")

        // --- reading Astria's answers ---
        let done = VZAIReply.prompt(from: Data(#"{"id": 91, "is_video": true, "video_prompt": "p", "seed": 5, "cost_mc": 132000, "images": ["https://mp.example/v.mp4"], "started_training_at": "2027-01-01T10:00:00.000Z", "created_at": "2027-01-01T09:59:00.000Z"}"#.utf8))
        check(done?.id == 91 && done?.isDone == true && done?.media == ["https://mp.example/v.mp4"] && done?.costMC == 132000 && done?.started == true && done?.seed == 5,
              "a finished video: its address is in `images`, its cost beside it")
        check(done?.createdAt != nil, "…and when it was made")
        let object = VZAIReply.prompt(from: Data(#"{"prompt": {"id": 92, "images": [{"url": "https://mp.example/w.mp4"}]}}"#.utf8))
        check(object?.id == 92 && object?.media == ["https://mp.example/w.mp4"], "media as objects, and a prompt inside \"prompt\", are read too")
        let waiting = VZAIReply.prompt(from: Data(#"{"id": 93, "images": [], "started_training_at": null}"#.utf8))
        check(waiting?.isSettled == false && waiting?.started == false, "no media and no error: still being worked on, and not yet begun")
        check(VZAIReply.prompt(from: Data(#"{"id": 94, "images": []}"#.utf8))?.started == nil, "when Astria doesn't say whether it has begun, neither do we")
        let bad = VZAIReply.prompt(from: Data(#"{"id": 95, "images": [], "user_error": "Input video is too short"}"#.utf8))
        check(bad?.isSettled == true && bad?.isDone == false && bad?.failure == "Input video is too short", "a generation that failed says why")
        check(VZAIReply.prompt(from: Data(#"[{"id": 96}]"#.utf8))?.id == 96 && VZAIReply.prompt(from: Data("<html>".utf8)) == nil, "a list's first item is the prompt; a page is not one")
        check(VZAIReply.prompts(from: Data(#"[{"id": 1}, {"id": 2, "video_prompt": "x"}, "junk"]"#.utf8)).map(\.id) == [1, 2], "a list of prompts is read item by item")
        // a video's results can hold a picture too (the first frame), in no promised order
        let mixed = VZAIReply.prompt(from: Data(#"{"id": 97, "images": ["https://mp.example/a/first.jpg?sig=1", "https://mp.example/a/out.mp4?sig=1"]}"#.utf8))!
        check(mixed.kinds == ["image", "video"] && mixed.candidates(video: true) == ["https://mp.example/a/out.mp4?sig=1"], "of a picture and a video, the video is the video's result — whatever the order")
        check(mixed.candidates(video: false) == ["https://mp.example/a/first.jpg?sig=1"], "…and the picture is a picture job's")
        let bare = VZAIReply.prompt(from: Data(#"{"id": 98, "images": ["https://mp.example/x/abc123", {"url": "https://mp.example/x/def456", "content_type": "video/mp4"}, {"url": "https://mp.example/x/ghi789", "content_type": "image/png"}]}"#.utf8))!
        check(bare.kinds == ["", "video", "image"] && bare.candidates(video: true) == ["https://mp.example/x/def456", "https://mp.example/x/abc123"],
              "what is said to be a video comes first, then what isn't said to be anything; a stated picture never")
        let signed = "https://mp.example/x/abc123?X-Amz-Signature=zzz&Expires=9"
        check(VZAIReply.key(of: signed) == VZAIReply.key(of: "https://mp.example/x/abc123") && VZAIReply.key(of: signed) != VZAIReply.key(of: "https://mp.example/x/def456")
              && !VZAIReply.key(of: signed).contains("abc"), "an entry is known again whatever its signature, without its address being kept")
        check(bare.candidates(video: true, rejected: [VZAIReply.key(of: "https://mp.example/x/def456")]) == ["https://mp.example/x/abc123"], "one found not to be it is not fetched again")
        let onlyPicture = VZAIReply.prompt(from: Data(#"{"id": 99, "images": ["https://mp.example/a/first.png"]}"#.utf8))!
        check(onlyPicture.candidates(video: true).isEmpty && onlyPicture.isDone, "a video prompt that lists only a picture has no video to fetch yet")
        // what a file is, by its first bytes
        func head(_ bytes: [UInt8]) -> Data { Data(bytes + [UInt8](repeating: 0, count: max(0, 16 - bytes.count))) }
        check(VZAIReply.sniff(head([0, 0, 0, 0x20, 0x66, 0x74, 0x79, 0x70, 0x69, 0x73, 0x6F, 0x6D])) == .mp4, "an MP4 is told by its ftyp box")
        check(VZAIReply.sniff(head([0, 0, 0, 0x14, 0x66, 0x74, 0x79, 0x70, 0x71, 0x74, 0x20, 0x20])) == .mov, "…a QuickTime file by its brand")
        check(VZAIReply.sniff(head([0x1A, 0x45, 0xDF, 0xA3])) == .webm && VZAIReply.sniff(head([0xFF, 0xD8, 0xFF, 0xE0])) == .jpeg
              && VZAIReply.sniff(head([0x89, 0x50, 0x4E, 0x47])) == .png, "WebM, JPEG and PNG by their first bytes")
        check(VZAIReply.sniff(Data("RIFF\u{0}\u{0}\u{0}\u{0}WEBPVP8 ".utf8)) == .webp && VZAIReply.sniff(Data("GIF89a..........".utf8)) == .gif, "WebP and GIF")
        check(VZAIReply.sniff(Data("<!DOCTYPE html><html>".utf8)) == .text && VZAIReply.sniff(Data("  {\"error\": \"expired\"}".utf8)) == .text, "a page or a message is not a file")
        check(VZAIReply.sniff(Data()) == .unknown && VZAIReply.sniff(head([1, 2, 3, 4, 5, 6, 7, 8])) == .unknown, "anything else is not guessed at")
        check(VZAIReply.Sniffed.mp4.isVideo && VZAIReply.Sniffed.jpeg.isPicture && !VZAIReply.Sniffed.text.isVideo && VZAIReply.Sniffed.mov.ending == "mov", "each kind knows what it is")
        let ticket = VZAIReply.ticket(from: Data(#"{"signed_id": "abc", "public_url": "https://x", "direct_upload": {"url": "https://store.example/put", "headers": {"Content-Type": "video/mp4", "Content-MD5": "q"}}}"#.utf8))
        check(ticket?.signedID == "abc" && ticket?.url == "https://store.example/put" && ticket?.headers["Content-MD5"] == "q", "where a file goes, and its id")
        check(VZAIReply.ticket(from: Data(#"{"signed_id": "abc", "direct_upload": {"url": "http://plain.example/put"}}"#.utf8)) == nil, "a file is never sent to an address that isn't https")
        check(VZAIReply.balance(from: Data(#"{"id": 1, "usd_balance_mc": 2500000}"#.utf8)) == 2_500_000 && VZAICosts.text(2_500_000) == "$25.00" && VZAICosts.text(45_000) == "45.0¢",
              "the balance, and money said as money")
        // refusals
        func problem(_ status: Int, _ body: String, _ headers: [String: String] = [:]) -> VZAIReply.Problem { VZAIReply.problem(status: status, headers: headers, body: Data(body.utf8)) }
        check(problem(401, "HTTP Token: Access denied.").kind == .key, "401 is the key")
        check(problem(422, #"{"error": "video_resolution must be one of 480p, 720p, 1080p for seedance25"}"#).message.contains("must be one of") && problem(422, "{}").kind == .refused,
              "a 422 says what Astria said, and nothing was started")
        check(problem(422, #"{"video_prompt": ["can't be blank"]}"#).message.contains("video_prompt can't be blank"), "a 422 that is a map of fields is read too")
        check(problem(429, "", ["Retry-After": "40"]).kind == .limited && problem(429, "", ["retry-after": "40"]).retryAfter == 40, "429 is a pause, for as long as Astria asks")
        check(problem(504, "<html>gateway</html>").kind == .gateway && problem(504, "").maybeAccepted && problem(524, "").kind == .gateway, "a gateway's answer may hide an accepted request")
        check(problem(403, "<html><title>Just a moment...</title></html>").kind == .check && !problem(403, "<html>Just a moment</html>").maybeAccepted, "a browser check is the front door, not Astria")
        check(problem(403, "", ["cf-mitigated": "challenge"]).kind == .check && problem(403, "<html>error code: 1020</html>").kind == .blocked, "…told from a refusal of the connection")
        check(problem(413, "").kind == .tooLarge && problem(500, "{}").kind == .server && problem(500, "{}").maybeAccepted, "413 is too large; a 500 may have gone through")
        check(problem(402, #"{"error": "Insufficient balance"}"#).kind == .balance && problem(422, #"{"error": "Not enough credits"}"#).kind == .balance, "a balance that won't cover it is said as that")
        check(!problem(401, "x").advice.isEmpty && problem(504, "").advice.contains("before sending it again"), "every refusal comes with what to do")

        // --- the calls ---
        let mock = Mock()
        let client = VZAIClient(key: { "sd_test" }, transport: mock, gate: VZAIGate(gap: 0))
        mock.then(200, String(data: catalogData, encoding: .utf8) ?? "")
        if case .success(let live) = await client.catalog() {
            check(live.family("seedance26") != nil, "the live list is fetched and read")
        } else { check(false, "the live list is fetched") }
        check(mock.last?.url?.absoluteString == "https://api.astria.ai/cli/models" && mock.last?.value(forHTTPHeaderField: "Authorization") == nil,
              "…from Astria's catalog address, with no key")
        check(mock.last?.value(forHTTPHeaderField: "User-Agent") == VZAI.userAgent && mock.last?.value(forHTTPHeaderField: "Accept") == "application/json",
              "every request says what it is and asks for JSON")
        mock.then(200, #"{"usd_balance_mc": 1234500}"#)
        if case .success(let mc) = await client.balance() { check(mc == 1_234_500, "the balance is read") } else { check(false, "the balance is read") }
        check(mock.last?.url?.path == "/users" && mock.last?.value(forHTTPHeaderField: "Authorization") == "Bearer sd_test" && mock.last?.value(forHTTPHeaderField: "Idempotency-Key") == nil,
              "…with the key as a bearer token, and no idempotency key on a read")
        // the upload ticket
        mock.then(200, #"{"signed_id": "sid", "direct_upload": {"url": "https://store.example/put", "headers": {"Content-Type": "video/mp4"}}}"#)
        if case .success(let t) = await client.ticket(filename: "source.mp4", bytes: 1234, md5: "bWQ1", mime: "video/mp4", idempotencyKey: "k-up") {
            check(t.signedID == "sid", "a ticket for a file is read")
        } else { check(false, "a ticket for a file") }
        let sent = (mock.last?.httpBody).flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
        let blob = sent?["blob"] as? [String: Any]
        check(mock.last?.url?.path == "/api/direct_uploads" && blob?["filename"] as? String == "source.mp4" && (blob?["byte_size"] as? NSNumber)?.intValue == 1234
              && blob?["checksum"] as? String == "bWQ1" && blob?["content_type"] as? String == "video/mp4", "the file is described as Astria's own tool describes it")
        check(mock.last?.value(forHTTPHeaderField: "Idempotency-Key") == "k-up", "a write carries its idempotency key")
        // create: accepted
        mock.then(200, #"{"id": 501, "is_video": true, "video_model": "seedance25_edit_1080p", "video_prompt": "p", "cost_mc": 330000, "images": []}"#)
        let first = await client.create(fields: form, tune: catalog.defaultTuneID, idempotencyKey: "videoza-abc")
        if case .accepted(let p) = first { check(p.id == 501 && p.costMC == 330_000 && !p.isSettled, "an accepted generation gives its id and cost at once") }
        else { check(false, "an accepted generation") }
        check(mock.last?.url?.path == "/tunes/6068121/prompts" && mock.last?.httpMethod == "POST", "it is posted under the catalog's default tune")
        check(mock.last?.value(forHTTPHeaderField: "Idempotency-Key") == "videoza-abc" && (mock.last?.value(forHTTPHeaderField: "Content-Type") ?? "").hasPrefix("multipart/form-data; boundary="),
              "…as a form, with the job's own idempotency key")
        check(String(data: mock.last?.httpBody ?? Data(), encoding: .utf8)?.contains("seedance25_edit") == true, "…carrying the request's fields")
        mock.then(201, #"{"id": 502, "images": []}"#)
        _ = await client.create(fields: form, tune: nil, idempotencyKey: "videoza-def")
        check(mock.last?.url?.path == "/prompts", "with no tune known it is posted to /prompts, as Astria's own tool does")
        // create: refused / not sent / unknown
        mock.then(422, #"{"error": "video_duration is not allowed for this model"}"#)
        if case .refused(let p) = await client.create(fields: form, tune: 1, idempotencyKey: "k1") { check(p.kind == .refused && p.message.contains("not allowed"), "a refusal is a refusal: nothing was started") }
        else { check(false, "a 422 is a refusal") }
        mock.thenFail(NSURLErrorNotConnectedToInternet)
        if case .notSent(let p) = await client.create(fields: form, tune: 1, idempotencyKey: "k2") { check(p.kind == .offline, "with no connection the request never left") }
        else { check(false, "offline is not-sent") }
        mock.thenFail(NSURLErrorTimedOut)
        if case .unknown(let p) = await client.create(fields: form, tune: 1, idempotencyKey: "k3") { check(p.kind == .lost && p.maybeAccepted, "a timeout after sending: it may be running") }
        else { check(false, "a timeout is unknown") }
        mock.thenFail(NSURLErrorNetworkConnectionLost)
        if case .unknown = await client.create(fields: form, tune: 1, idempotencyKey: "k4") { check(true, "a connection lost mid-way is unknown too") } else { check(false, "connection lost is unknown") }
        mock.then(504, "<html>504 Gateway Time-out</html>")
        if case .unknown(let p) = await client.create(fields: form, tune: 1, idempotencyKey: "k5") { check(p.kind == .gateway, "a gateway timeout is unknown — Astria says such a request was probably processed") }
        else { check(false, "504 is unknown") }
        mock.then(500, #"{"error": "Internal error"}"#)
        if case .unknown = await client.create(fields: form, tune: 1, idempotencyKey: "k6") { check(true, "a 500 is not taken as \"nothing happened\"") } else { check(false, "500 is unknown") }
        mock.then(429, "", headers: ["Retry-After": "1"])
        if case .refused(let p) = await client.create(fields: form, tune: 1, idempotencyKey: "k7") { check(p.kind == .limited, "\"too many requests\" is the door's answer: it went no further") }
        else { check(false, "429 is a refusal") }
        mock.then(200, "<html>ok</html>")
        if case .unknown = await client.create(fields: form, tune: 1, idempotencyKey: "k8") { check(true, "a success that names no generation is unknown") } else { check(false, "unreadable success is unknown") }
        let noKey = VZAIClient(key: { "" }, transport: mock, gate: VZAIGate(gap: 0))
        let before = mock.count
        if case .refused(let p) = await noKey.create(fields: form, tune: 1, idempotencyKey: "k9") { check(p.kind == .key && mock.count == before, "without a key nothing is sent at all") }
        else { check(false, "no key, no request") }
        // polling
        mock.then(200, #"{"id": 501, "images": ["https://mp.example/out.mp4"], "cost_mc": 330000}"#)
        if case .success(let p) = await client.prompt(501) { check(p.isDone && p.media.count == 1, "asked again, the generation is done") } else { check(false, "a prompt is fetched") }
        check(mock.last?.url?.path == "/prompts/501.json" && mock.last?.httpMethod == "GET", "…at the address Astria's own tool polls")
        // finding a request whose answer was lost
        let since = Date(timeIntervalSince1970: 1_798_800_000)
        mock.then(200, #"[{"id": 700, "video_prompt": "other", "seed": 1, "created_at": "2027-01-01T12:00:00.000Z"}, {"id": 701, "video_prompt": " p ", "seed": 424242, "created_at": "2027-01-01T12:00:00.000Z"}]"#)
        if case .success(let p) = await client.find(prompt: "p", seed: 424242, since: since) { check(p?.id == 701, "a lost request is found again by its words and its seed") } else { check(false, "find") }
        mock.then(200, #"[{"id": 702, "video_prompt": "p", "seed": 9, "created_at": "2027-01-01T12:00:00.000Z"}]"#)
        if case .success(let p) = await client.find(prompt: "p", seed: 424242, since: since) { check(p == nil, "the same words with another seed is another request") } else { check(false, "find") }
        mock.then(200, #"[{"id": 703, "video_prompt": "p", "seed": 424242, "created_at": "2026-12-25T12:00:00.000Z"}]"#)
        if case .success(let p) = await client.find(prompt: "p", seed: 424242, since: since) { check(p == nil, "…and so is one made before this one was sent") } else { check(false, "find") }
        mock.then(503, "")
        if case .failure = await client.find(prompt: "p", seed: 424242, since: since) { check(true, "when the list can't be had, that is said — not \"not there\"") } else { check(false, "find failure") }
        // Astria's writer
        mock.then(200, #"{"video_prompt": "Edit video 1. Replace the sky with a storm."}"#)
        if case .success(let words) = await client.compose(brief: "stormy sky") { check(words.hasPrefix("Edit video 1"), "Astria's own writer answers with a prompt") } else { check(false, "compose") }
        let asked = (mock.last?.httpBody).flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
        check(mock.last?.url?.path == "/variate/prompt" && asked?["brief"] as? String == "stormy sky" && (asked?["tune_ids"] as? [Any])?.isEmpty == true, "…asked as Astria's Variate asks it")
        // no key ever in an address
        check(!mock.requests.contains { ($0.url?.absoluteString ?? "").contains("sd_test") }, "the key is never part of an address")

        // --- the gate ---
        let gate = VZAIGate(gap: 0)
        await gate.limited(retryAfter: 2)
        let held = await gate.held
        check(held > 1 && held <= 2.1, "after \"too many requests\" every call waits as long as Astria asked")
        check(VZAIPoll.pause(retryAfter: nil, strikes: 1) == 30 && VZAIPoll.pause(retryAfter: nil, strikes: 3) == 120 && VZAIPoll.pause(retryAfter: nil, strikes: 9) == 240
              && VZAIPoll.pause(retryAfter: 900, strikes: 1) == 300, "without a time from Astria the pause doubles, to four minutes")
        check(VZAIPoll.wait(after: 0) == 5 && VZAIPoll.wait(after: 6) == 12 && VZAIPoll.wait(after: 100) == 60, "a job is asked about every 5 s at first, then less often, to a minute")
        var rising = true
        for i in 1..<40 where VZAIPoll.wait(after: i) < VZAIPoll.wait(after: i - 1) { rising = false }
        check(rising, "…never more often as time goes on")

        // --- the store ---
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("vzai-\(UUID().uuidString)")
        var store = VZAIStore(folder: folder)
        var job = VZAIJob()
        job.request = edit; job.projectID = "P1"; job.clipID = "C1"; job.mediaID = "M1"; job.sourceStart = 12.5; job.sourceSeconds = 6
        check(job.idempotencyKey.hasPrefix("videoza-") && job.idempotencyKey.count == 40 && job.idempotencyKey.count <= 128, "a job has an idempotency key of its own from the start")
        check(VZAIJob().idempotencyKey != job.idempotencyKey, "…different from every other job's")
        store.put(job)
        store.change(job.id) { $0.state = .uploading; $0.transfer = 0.4 }
        store.change(job.id) { $0.promptID = 501; $0.tuneID = 6068121; $0.state = .submitted; $0.submittedAt = Date(timeIntervalSince1970: 1_798_800_100); $0.costMC = 330_000 }
        store = VZAIStore(folder: folder)                     // (the app was closed and opened again)
        let back = store.job(job.id)
        check(back?.promptID == 501 && back?.state == .submitted && back?.idempotencyKey == job.idempotencyKey && back?.request == edit
              && back?.sourceStart == 12.5 && back?.clipID == "C1" && back?.costMC == 330_000, "a job is on disk the moment it changes, and read back whole")
        check(back?.isOutstanding == true && back?.isWorking == true && back?.isFinished == false, "a submitted job is outstanding")
        var second = VZAIJob(); second.state = .ready; second.group = "G"; second.piece = 1
        store.put(second)
        check(store.all.count == 2 && store.job(second.id)?.isFinished == true, "jobs are kept side by side")
        // one unreadable job doesn't lose the rest; a cut-short file falls back to the copy before
        let file = folder.appendingPathComponent("jobs.json")
        if var list = (try? JSONSerialization.jsonObject(with: Data(contentsOf: file))) as? [Any] {
            list.append(["id": 5, "state": "nonsense"])
            try? JSONSerialization.data(withJSONObject: list).write(to: file)
            check(VZAIStore(folder: folder).all.count == 2, "a job that can't be read doesn't lose the others")
        } else { check(false, "the store's file is a list") }
        store = VZAIStore(folder: folder)
        store.change(second.id) { $0.state = .applied }       // (a write: the file before it becomes the copy)
        try? FileManager.default.removeItem(at: file)
        check(VZAIStore(folder: folder).all.count == 2, "with the file gone, the copy kept from the write before is read")
        store.remove(job.id)
        check(VZAIStore(folder: folder).all.map(\.id) == [second.id], "a job removed stays removed")
        try? FileManager.default.removeItem(at: folder)
        // states, in words
        check(VZAIJob.State.queued.title == "Waiting its turn" && VZAIJob.State.applied.title == "On the timeline", "a state is said in words")
        var titled = VZAIJob(); titled.request.instructions = ["Make it snow", "lighter"]
        check(titled.title == "lighter" && VZAIJob().title == "Edit clip", "a job is called by its latest instruction")

        // --- what things cost before ---
        var paid: [VZAIJob] = []
        for (seconds, mc) in [(5.0, 132_000), (5.2, 136_000), (10.0, 268_000)] {
            var j = VZAIJob(); j.request.family = "seedance26"; j.request.resolution = "1080p"; j.resultSeconds = seconds; j.costMC = mc; paid.append(j)
        }
        let same = VZAICosts.known(family: "seedance26", resolution: "1080p", seconds: 5, in: paid)
        check(same?.from == 2 && same?.scaled == false && abs((same?.dollars ?? 0) - 1.34) < 0.001, "the same length before: the average of what those cost")
        let other = VZAICosts.known(family: "seedance26", resolution: "1080p", seconds: 8, in: paid)
        check(other?.scaled == true && other?.from == 3 && abs((other?.dollars ?? 0) - 2.13) < 0.03, "another length: by the second, and said to be so")
        check(VZAICosts.known(family: "seedance26", resolution: "4k", seconds: 5, in: paid) == nil && VZAICosts.known(family: "kling40_edit", resolution: "1080p", seconds: 5, in: paid) == nil,
              "nothing to go by is nothing said — no price is made up")

        print("\(passed) passed, \(failed) failed")
        if failed > 0 { exit(1) }
    }
}
