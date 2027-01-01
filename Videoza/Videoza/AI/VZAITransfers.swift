import Foundation
import UIKit
import CryptoKit

/// The calls that are answered at once (`VZAIClient`'s): a session of the app's own. It doesn't wait for a
/// connection — with none, the request that costs money must be known at once not to have left.
nonisolated struct VZAISessionTransport: VZAITransport {
    static let session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.waitsForConnectivity = false
        c.timeoutIntervalForRequest = 60
        c.timeoutIntervalForResource = 120
        c.httpMaximumConnectionsPerHost = 4
        c.httpShouldSetCookies = false
        c.requestCachePolicy = .reloadIgnoringLocalCacheData
        return URLSession(configuration: c)
    }()

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let (data, response) = try await Self.session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
        return (data, http)
    }
}

/// **The files, sent and fetched by iOS itself.** A video going up to Astria's storage and a result coming
/// down are handed to a *background* session: iOS carries them on with Videoza suspended, the phone locked or
/// the app gone, and wakes the app when one finishes. Both are whole files on disk — never a video in memory.
///
/// A task is known by its description: `up|<job>|<slot>` or `down|<job>`. That is all that is needed to pick
/// the thread up again after the app has been closed and opened: the session is made again under the same
/// name and iOS reports what finished in the meantime.
///
/// What is *not* done here: asking Astria how a generation is getting on. iOS gives a suspended app no way to
/// keep asking, and Astria has no way to tell a phone (its "callback" wants a server). So a generation is
/// followed while the app is in front, looked at whenever iOS grants a background refresh, and always on
/// coming back — see `VZAIDirector`.
nonisolated final class VZAITransfers: NSObject, URLSessionTaskDelegate, URLSessionDownloadDelegate, @unchecked Sendable {
    static let shared = VZAITransfers()
    static let identifier = (Bundle.main.bundleIdentifier ?? "Videoza") + ".ai.transfers"

    enum Event: Sendable {
        case progress(job: String, fraction: Double)
        /// `token`: the end of the id this upload was for (a slot can have had an earlier upload that lost its place).
        case uploaded(job: String, slot: String, token: String)
        case uploadFailed(job: String, slot: String, why: String, lostConnection: Bool)
        /// The result is at `file` (inside the job's folder already).
        case downloaded(job: String, file: URL)
        case downloadFailed(job: String, why: String, expired: Bool)
    }

    private let lock = NSLock()
    private var handler: (@Sendable (Event) -> Void)?
    private var wake: (() -> Void)?
    /// Where a finished download is to be put, by job (told before the download starts; rebuilt from the job's
    /// folder after a relaunch).
    private var destinations: [String: URL] = [:]
    private var fallbackFolder: URL?
    /// iOS said "that is everything" before anyone had handed over what to call then.
    private var finishedEarly = false

    private lazy var session: URLSession = {
        let c = URLSessionConfiguration.background(withIdentifier: Self.identifier)
        c.isDiscretionary = false                // (asked for by the person, now — not "when convenient")
        c.sessionSendsLaunchEvents = true
        c.allowsCellularAccess = true
        c.httpShouldSetCookies = false
        c.timeoutIntervalForResource = 6 * 3600
        return URLSession(configuration: c, delegate: self, delegateQueue: nil)
    }()

    /// Starts listening (and, after a relaunch, has iOS hand over what finished while the app was away).
    /// `jobsFolder`: where each job's folder is, for a download that finishes before anyone has said where to put it.
    func listen(jobsFolder: URL, _ handler: @escaping @Sendable (Event) -> Void) {
        lock.lock(); self.handler = handler; fallbackFolder = jobsFolder; lock.unlock()
        _ = session
    }

    /// iOS woke the app for this session: `done` is called when everything it had to report has been handled.
    func woken(_ done: @escaping () -> Void) {
        lock.lock()
        let already = finishedEarly
        finishedEarly = false
        if !already { wake = done }
        lock.unlock()
        _ = session
        // (The session is made at launch, so its "finished" can come before this call: then it is answered now.)
        if already { DispatchQueue.main.asyncAfter(deadline: .now() + 1) { done() } }
    }

    /// The descriptions of the tasks iOS still has.
    func live() async -> Set<String> {
        await withCheckedContinuation { (c: CheckedContinuation<Set<String>, Never>) in
            session.getAllTasks { tasks in
                c.resume(returning: Set(tasks.filter { $0.state == .running || $0.state == .suspended }.compactMap(\.taskDescription)))
            }
        }
    }

    /// Sends `file` to `ticket`'s address: the raw bytes, with exactly the headers Astria's storage asked for
    /// and **no key** (the address itself is the permission, which is why it is never logged).
    func upload(_ file: URL, ticket: VZAIReply.Ticket, job: String, slot: String) {
        guard let url = URL(string: ticket.url) else { emit(.uploadFailed(job: job, slot: slot, why: "Astria gave no address for the file.", lostConnection: false)); return }
        var request = URLRequest(url: url)
        request.httpMethod = "PUT"
        for (k, v) in ticket.headers { request.setValue(v, forHTTPHeaderField: k) }
        let description = "up|\(job)|\(slot)|\(Self.token(ticket.signedID))"
        let prefix = "up|\(job)|\(slot)|"
        let session = self.session
        let sending = request                    // (as it now is: the closure below may not hold something still changeable)
        // An earlier upload of the same file is stopped first: only one may finish, and it must be this one.
        session.getAllTasks { tasks in
            for t in tasks where t.taskDescription?.hasPrefix(prefix) == true { t.cancel() }
            let task = session.uploadTask(with: sending, fromFile: file)
            task.taskDescription = description
            task.resume()
        }
    }

    /// The end of an upload's id, to tell one upload of a file from another (letters and digits only).
    static func token(_ signedID: String) -> String {
        String(signedID.filter { $0.isLetter || $0.isNumber }.suffix(20))
    }

    func download(_ address: String, job: String, to destination: URL) {
        guard let url = URL(string: address), url.scheme == "https" else { emit(.downloadFailed(job: job, why: "Astria gave no address for the result.", expired: false)); return }
        lock.lock(); destinations[job] = destination; lock.unlock()
        var request = URLRequest(url: url)
        request.setValue(VZAI.userAgent, forHTTPHeaderField: "User-Agent")
        let task = session.downloadTask(with: request)
        task.taskDescription = "down|\(job)"
        task.resume()
    }

    /// Stops whatever is under way for `job`.
    func cancel(job: String) {
        session.getAllTasks { tasks in
            for t in tasks where t.taskDescription?.split(separator: "|").dropFirst().first.map(String.init) == job { t.cancel() }
        }
    }

    private func emit(_ event: Event) {
        lock.lock(); let h = handler; lock.unlock()
        h?(event)
    }

    private static func parts(_ task: URLSessionTask) -> (kind: String, job: String, slot: String, token: String)? {
        let p = (task.taskDescription ?? "").split(separator: "|", omittingEmptySubsequences: false).map(String.init)
        guard p.count >= 2 else { return nil }
        return (p[0], p[1], p.count > 2 ? p[2] : "", p.count > 3 ? p[3] : "")
    }

    // MARK: URLSession

    func urlSession(_ session: URLSession, task: URLSessionTask, didSendBodyData bytesSent: Int64, totalBytesSent: Int64, totalBytesExpectedToSend: Int64) {
        guard let p = Self.parts(task), p.kind == "up", totalBytesExpectedToSend > 0 else { return }
        emit(.progress(job: p.job, fraction: Double(totalBytesSent) / Double(totalBytesExpectedToSend)))
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didWriteData bytesWritten: Int64, totalBytesWritten: Int64,
                    totalBytesExpectedToWrite: Int64) {
        guard let p = Self.parts(downloadTask), totalBytesExpectedToWrite > 0 else { return }
        emit(.progress(job: p.job, fraction: Double(totalBytesWritten) / Double(totalBytesExpectedToWrite)))
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
        guard let p = Self.parts(downloadTask) else { return }
        let status = (downloadTask.response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else {
            // (An address that has gone stale answers 403 / 404 / 410: it is asked for afresh.)
            emit(.downloadFailed(job: p.job, why: "The result couldn't be fetched (\(status)).", expired: [401, 403, 404, 410].contains(status)))
            return
        }
        lock.lock()
        var destination = destinations[p.job]
        destinations[p.job] = nil
        let fallback = fallbackFolder
        lock.unlock()
        if destination == nil, let fallback {
            // (Finished while the app was closed: its place is the job's folder, named by what came.)
            let ext = downloadTask.response?.suggestedFilename.map { ($0 as NSString).pathExtension }.flatMap { $0.isEmpty ? nil : $0 }
                ?? downloadTask.originalRequest?.url?.pathExtension ?? "mp4"
            destination = fallback.appendingPathComponent(p.job, isDirectory: true).appendingPathComponent("result." + (ext.isEmpty ? "mp4" : ext.lowercased()))
        }
        guard let destination else { emit(.downloadFailed(job: p.job, why: "There was nowhere to put the result.", expired: false)); return }
        // (Now, in this call: the file iOS hands over is gone when it returns.)
        do {
            try FileManager.default.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
            try? FileManager.default.removeItem(at: destination)
            try FileManager.default.moveItem(at: location, to: destination)
            emit(.downloaded(job: p.job, file: destination))
        } catch {
            emit(.downloadFailed(job: p.job, why: "The result couldn't be kept — the iPhone may be full.", expired: false))
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let p = Self.parts(task) else { return }
        if p.kind == "up" {
            let status = (task.response as? HTTPURLResponse)?.statusCode ?? 0
            if let error {
                let code = (error as NSError).code
                if code == NSURLErrorCancelled { return }
                emit(.uploadFailed(job: p.job, slot: p.slot, why: "The upload was interrupted.", lostConnection: true))
            } else if (200..<400).contains(status) {
                emit(.uploaded(job: p.job, slot: p.slot, token: p.token))
            } else {
                emit(.uploadFailed(job: p.job, slot: p.slot, why: "Astria's storage refused the file (\(status)).", lostConnection: false))
            }
        } else if let error {
            if (error as NSError).code == NSURLErrorCancelled { return }
            emit(.downloadFailed(job: p.job, why: "The download was interrupted.", expired: false))
        }
    }

    func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        lock.lock()
        let done = wake
        wake = nil
        if done == nil { finishedEarly = true }
        lock.unlock()
        guard let done else { return }
        // (After a moment: the events just delivered have work of their own to start on the main thread.)
        nonisolated(unsafe) let call = done
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { call() }
    }
}

nonisolated enum VZAIFiles {
    /// A file's MD5 as base64 (what Astria's storage checks an upload against), read a megabyte at a time.
    static func md5(of url: URL) -> String? {
        guard let handle = try? FileHandle(forReadingFrom: url) else { return nil }
        defer { try? handle.close() }
        var hash = Insecure.MD5()
        while true {
            guard let chunk = try? handle.read(upToCount: 1 << 20), !chunk.isEmpty else { break }
            hash.update(data: chunk)
        }
        return Data(hash.finalize()).base64EncodedString()
    }

    static func size(of url: URL) -> Int64 {
        Int64((try? url.resourceValues(forKeys: [.fileSizeKey]))?.fileSize ?? 0)
    }

    /// The kind Astria is told a file is, by its ending (its storage takes pictures, video and sound).
    static func mime(for url: URL) -> String {
        switch url.pathExtension.lowercased() {
        case "mp4", "m4v": return "video/mp4"
        case "mov": return "video/quicktime"
        case "webm": return "video/webm"
        case "jpg", "jpeg": return "image/jpeg"
        case "png": return "image/png"
        case "webp": return "image/webp"
        case "heic": return "image/heic"
        case "heif": return "image/heif"
        case "avif": return "image/avif"
        case "gif": return "image/gif"
        case "m4a", "aac": return "audio/mp4"
        case "mp3": return "audio/mpeg"
        case "wav": return "audio/wav"
        case "aif", "aiff": return "audio/aiff"
        default: return "application/octet-stream"
        }
    }
}
