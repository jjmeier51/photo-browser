import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// How a request reaches Astria. The app's is a `URLSession` (`VZAISessionTransport`); the tests' answers with
/// what a test wrote, so every path below is run without a network or a bill.
nonisolated protocol VZAITransport: Sendable {
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse)
}

/// Spaces the calls out and holds them all when Astria says "too many" — one for the whole app, so a queue of
/// jobs can't hammer the door between them. (Photo Browser for Mac's `Gate`.)
actor VZAIGate {
    static let shared = VZAIGate()
    private var last = Date.distantPast
    private var heldUntil = Date.distantPast
    private var strikes = 0
    private let gap: Double

    init(gap: Double = 0.3) { self.gap = gap }

    /// How long from now until calls are let through (0: now).
    var held: Double { max(0, heldUntil.timeIntervalSinceNow) }

    func pass() async {
        let now = Date()
        let at = max(heldUntil, last.addingTimeInterval(gap))
        last = max(now, at)
        let wait = at.timeIntervalSince(now)
        if wait > 0 { try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000)) }
    }

    func limited(retryAfter: Double?) {
        strikes += 1
        heldUntil = Date().addingTimeInterval(VZAIPoll.pause(retryAfter: retryAfter, strikes: strikes))
    }

    func wentThrough() { strikes = 0 }
}

/// **Astria, as AI Director uses it.** Every call is one of these; each says in its comment where its shape was
/// read. The key is never logged, and neither are the addresses files are sent to or fetched from.
nonisolated struct VZAIClient: Sendable {
    var key: @Sendable () -> String
    var transport: VZAITransport
    var gate: VZAIGate = .shared

    /// What became of the request that costs money.
    enum Sent: Equatable, Sendable {
        /// Astria has it: this is the prompt, and its id is to be written down before anything else is done.
        case accepted(VZAIReply.Prompt)
        /// Astria said no. Nothing was started.
        case refused(VZAIReply.Problem)
        /// It never left the phone (no connection). Nothing was started; it can be sent again as it is.
        case notSent(VZAIReply.Problem)
        /// It left, and no answer that can be trusted came back. It may be running. **Never sent again without
        /// the person's say** — and then with the same `Idempotency-Key`, which Astria answers with the request
        /// it already accepted.
        case unknown(VZAIReply.Problem)
    }

    // MARK: Plumbing

    private func request(_ method: String, _ path: String, query: [(String, String)] = [], timeout: Double = 30, auth: Bool = true) -> URLRequest? {
        guard var parts = URLComponents(string: VZAI.base + path) else { return nil }
        if !query.isEmpty { parts.queryItems = query.map { URLQueryItem(name: $0.0, value: $0.1) } }
        guard let url = parts.url else { return nil }
        var r = URLRequest(url: url)
        r.httpMethod = method
        r.timeoutInterval = timeout
        r.setValue("application/json", forHTTPHeaderField: "Accept")
        r.setValue(VZAI.userAgent, forHTTPHeaderField: "User-Agent")
        if auth { r.setValue("Bearer \(key())", forHTTPHeaderField: "Authorization") }
        return r
    }

    private static func headers(_ response: HTTPURLResponse) -> [String: String] {
        var out: [String: String] = [:]
        for (k, v) in response.allHeaderFields { out["\(k)"] = "\(v)" }
        return out
    }

    /// A transport error that means the request never reached anyone.
    static func neverLeft(_ error: Error) -> Bool {
        let code = (error as NSError).code
        let domain = (error as NSError).domain
        guard domain == NSURLErrorDomain else { return false }
        return [NSURLErrorCannotConnectToHost, NSURLErrorCannotFindHost, NSURLErrorDNSLookupFailed, NSURLErrorNotConnectedToInternet,
                NSURLErrorSecureConnectionFailed, NSURLErrorServerCertificateUntrusted, NSURLErrorInternationalRoamingOff,
                NSURLErrorDataNotAllowed, NSURLErrorCallIsActive].contains(code)
    }

    private static func lost(_ error: Error) -> VZAIReply.Problem {
        neverLeft(error) ? VZAIReply.Problem(kind: .offline, message: "There is no connection to Astria.")
                         : VZAIReply.Problem(kind: .lost, message: "The connection was lost before Astria answered.")
    }

    /// A read: the answer's body, or why not. A "too many requests" also holds the gate for everyone.
    private func get(_ path: String, query: [(String, String)] = [], auth: Bool = true) async -> Result<Data, VZAIReply.Problem> {
        if auth, key().isEmpty { return .failure(VZAIReply.Problem(kind: .key, message: "No Astria API key has been entered.")) }
        guard let r = request("GET", path, query: query, auth: auth) else { return .failure(VZAIReply.Problem(kind: .other, message: "That address couldn't be made.")) }
        await gate.pass()
        do {
            let (data, response) = try await transport.send(r)
            if (200..<300).contains(response.statusCode) { await gate.wentThrough(); return .success(data) }
            let problem = VZAIReply.problem(status: response.statusCode, headers: Self.headers(response), body: data)
            if problem.kind == .limited || problem.kind == .check { await gate.limited(retryAfter: problem.retryAfter) }
            return .failure(problem)
        } catch {
            return .failure(Self.lost(error))
        }
    }

    // MARK: Reads (free)

    /// The live list of models. No key is sent: it is the one address that wants none.
    func catalog() async -> Result<VZAICatalog, VZAIReply.Problem> {
        switch await get("/cli/models", auth: false) {
        case .success(let data):
            guard let c = VZAICatalog.parse(data) else { return .failure(VZAIReply.Problem(kind: .other, message: "Astria's list of models couldn't be read.")) }
            return .success(c)
        case .failure(let p): return .failure(p)
        }
    }

    /// The account's balance (thousandths of a cent) — also the check that the key is right.
    func balance() async -> Result<Int, VZAIReply.Problem> {
        switch await get("/users") {
        case .success(let data):
            guard let mc = VZAIReply.balance(from: data) else { return .failure(VZAIReply.Problem(kind: .other, message: "Astria didn't say what the balance is.")) }
            return .success(mc)
        case .failure(let p): return .failure(p)
        }
    }

    /// One prompt, as it stands (`GET /prompts/{id}.json` — what Astria's own tool polls).
    func prompt(_ id: Int) async -> Result<VZAIReply.Prompt, VZAIReply.Problem> {
        switch await get("/prompts/\(id).json") {
        case .success(let data):
            guard let p = VZAIReply.prompt(from: data) else { return .failure(VZAIReply.Problem(kind: .other, message: "Astria's answer about that generation couldn't be read.")) }
            return .success(p)
        case .failure(let p): return .failure(p)
        }
    }

    /// The account's newest prompts (`GET /prompts`), newest first as Astria lists them.
    func recent(limit: Int = 40) async -> Result<[VZAIReply.Prompt], VZAIReply.Problem> {
        switch await get("/prompts", query: [("limit", String(max(1, min(120, limit))))]) {
        case .success(let data): return .success(VZAIReply.prompts(from: data))
        case .failure(let p): return .failure(p)
        }
    }

    /// The prompt a request of ours became, when its answer never arrived: among the newest, the one with our
    /// words and our seed, made no earlier than we sent it. nil: not there (or not yet).
    /// `excluding`: prompts other jobs already have (two pieces of one long edit carry the same words).
    func find(prompt words: String, seed: Int, since: Date, excluding: Set<Int> = []) async -> Result<VZAIReply.Prompt?, VZAIReply.Problem> {
        switch await recent(limit: 60) {
        case .success(let list):
            let mine = list.first { p in
                if excluding.contains(p.id) { return false }
                let same = p.videoPrompt.trimmingCharacters(in: .whitespacesAndNewlines) == words.trimmingCharacters(in: .whitespacesAndNewlines)
                    || (p.videoPrompt.isEmpty && p.text.trimmingCharacters(in: .whitespacesAndNewlines) == words.trimmingCharacters(in: .whitespacesAndNewlines))
                guard same else { return false }
                if let s = p.seed, seed != 0, s != seed { return false }
                if let made = p.createdAt, made < since.addingTimeInterval(-60) { return false }
                return true
            }
            return .success(mine)
        case .failure(let p): return .failure(p)
        }
    }

    // MARK: Writes

    private func post(_ path: String, body: Data, contentType: String, idempotencyKey: String, timeout: Double) async -> Sent {
        guard !key().isEmpty else { return .refused(VZAIReply.Problem(kind: .key, message: "No Astria API key has been entered.")) }
        guard var r = request("POST", path, timeout: timeout) else { return .refused(VZAIReply.Problem(kind: .other, message: "That address couldn't be made.")) }
        r.setValue(contentType, forHTTPHeaderField: "Content-Type")
        // (On every write, as Astria's own tool does: a repeat of the same write with the same key is answered
        // with what the first one did, not done twice.)
        r.setValue(idempotencyKey, forHTTPHeaderField: "Idempotency-Key")
        r.httpBody = body
        await gate.pass()
        do {
            let (data, response) = try await transport.send(r)
            if (200..<300).contains(response.statusCode) {
                await gate.wentThrough()
                if let p = VZAIReply.prompt(from: data) { return .accepted(p) }
                // (A success that names no prompt: something was done and we can't say what.)
                return .unknown(VZAIReply.Problem(kind: .lost, message: "Astria answered, but not with a generation that can be read."))
            }
            let problem = VZAIReply.problem(status: response.statusCode, headers: Self.headers(response), body: data)
            if problem.kind == .limited || problem.kind == .check { await gate.limited(retryAfter: problem.retryAfter) }
            // (A "too many requests" and a front-door page are answers from the door: the request went no further.)
            return problem.maybeAccepted ? .unknown(problem) : .refused(problem)
        } catch {
            return Self.neverLeft(error) ? .notSent(Self.lost(error)) : .unknown(Self.lost(error))
        }
    }

    /// **The one that costs money.** `fields` as the request made them; posted under `tune` when there is one
    /// (`POST /tunes/{id}/prompts`, as Astria's documentation writes it) and to `POST /prompts` when there is
    /// not (as Astria's own tool does for a video with no image model).
    func create(fields: [(name: String, value: String)], tune: Int?, idempotencyKey: String) async -> Sent {
        let boundary = "VZ-" + idempotencyKey.suffix(24)
        let body = VZAIForm.body(fields, boundary: boundary)
        let path = tune.map { "/tunes/\($0)/prompts" } ?? "/prompts"
        // (Astria's front door waits 30 s for an answer; a little longer here, so that a slow "yes" is heard.)
        return await post(path, body: body, contentType: "multipart/form-data; boundary=\(boundary)", idempotencyKey: idempotencyKey, timeout: 45)
    }

    /// Asks where a file is to be sent (`POST /api/direct_uploads`, the first step of Astria's own way of
    /// taking files: the bytes then go straight to its storage, not through the API, and the file is named in
    /// a request by the `signed_id` this returns). `md5`: the file's MD5 as base64, which the storage checks.
    func ticket(filename: String, bytes: Int64, md5: String, mime: String, idempotencyKey: String) async -> Result<VZAIReply.Ticket, VZAIReply.Problem> {
        guard !key().isEmpty else { return .failure(VZAIReply.Problem(kind: .key, message: "No Astria API key has been entered.")) }
        guard var r = request("POST", "/api/direct_uploads") else { return .failure(VZAIReply.Problem(kind: .other, message: "That address couldn't be made.")) }
        let blob: [String: Any] = ["blob": ["filename": filename, "byte_size": bytes, "checksum": md5, "content_type": mime]]
        guard let body = try? JSONSerialization.data(withJSONObject: blob) else { return .failure(VZAIReply.Problem(kind: .other, message: "The file couldn't be described.")) }
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        r.setValue(idempotencyKey, forHTTPHeaderField: "Idempotency-Key")
        r.httpBody = body
        await gate.pass()
        do {
            let (data, response) = try await transport.send(r)
            guard (200..<300).contains(response.statusCode) else {
                let problem = VZAIReply.problem(status: response.statusCode, headers: Self.headers(response), body: data)
                if problem.kind == .limited || problem.kind == .check { await gate.limited(retryAfter: problem.retryAfter) }
                return .failure(problem)
            }
            await gate.wentThrough()
            guard let t = VZAIReply.ticket(from: data) else { return .failure(VZAIReply.Problem(kind: .other, message: "Astria didn't say where to send the file.")) }
            return .success(t)
        } catch {
            return .failure(Self.lost(error))
        }
    }

    /// Astria's own writer of video-edit prompts (`POST /variate/prompt`, body `brief` + `tune_ids`, answer
    /// `video_prompt`) — the step its "Variate" workflow takes before it generates. Used only when the person
    /// asks for it.
    func compose(brief: String) async -> Result<String, VZAIReply.Problem> {
        guard !key().isEmpty else { return .failure(VZAIReply.Problem(kind: .key, message: "No Astria API key has been entered.")) }
        guard var r = request("POST", "/variate/prompt", timeout: 45),
              let body = try? JSONSerialization.data(withJSONObject: ["brief": brief, "tune_ids": [String]()] as [String: Any]) else {
            return .failure(VZAIReply.Problem(kind: .other, message: "That request couldn't be made."))
        }
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        r.setValue("videoza-" + UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased(), forHTTPHeaderField: "Idempotency-Key")
        r.httpBody = body
        await gate.pass()
        do {
            let (data, response) = try await transport.send(r)
            guard (200..<300).contains(response.statusCode) else {
                return .failure(VZAIReply.problem(status: response.statusCode, headers: Self.headers(response), body: data))
            }
            await gate.wentThrough()
            guard let d = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
                  let words = d["video_prompt"] as? String, !words.isEmpty else {
                return .failure(VZAIReply.Problem(kind: .other, message: "Astria didn't write anything."))
            }
            return .success(words)
        } catch {
            return .failure(Self.lost(error))
        }
    }
}
