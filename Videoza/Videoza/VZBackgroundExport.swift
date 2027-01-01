import Foundation
import UIKit
import BackgroundTasks

/// **Exporting with Videoza out of sight.**
///
/// From iOS 26 an app can ask for a *continued processing task* for work the person has just started: iOS shows
/// its progress as a Live Activity — on the Lock Screen and in the Dynamic Island, with a way to stop it — and
/// lets the work run on while the person uses something else. Apple shows a video export as the example.
///
/// Drawing video needs the graphics chip, and iOS gives the chip to a background task only where the device
/// allows it (`BGTaskScheduler.supportedResources` — Apple publishes no list, so it is asked at run time) and only
/// to an app built with the **Background GPU Access** capability (`Config/Videoza.entitlements`:
/// `com.apple.developer.background-tasks.continued-processing.gpu`). So there are three ways an export goes on
/// once the app is left, and Videoza takes the best one on offer (`VEExportJob.resignedActive`):
///
/// 1. **With the chip** — the task was granted with it: the export simply carries on.
/// 2. **On the processor** — the task was granted without it: frames are drawn by Core Image's software renderer
///    while the app is away (`VZRenderMode`), several times slower, and back on the chip the moment the app
///    returns. Not for a project with a retouch: finding the face and body in each frame needs the chip, and
///    a frame drawn without them would be wrong, not just slow.
/// 3. **Held** — no task (iOS 17–25, or iOS refused), a retouched project without the chip, or way 2 failing:
///    the export stops at a frame, keeps what it has made, and carries on when the app is in front
///    (`VEExportGate`, `VEExportService`).
///
/// Whatever the way, a task that iOS ends — the person stopping it from the Lock Screen, or iOS needing the
/// resources; the two can't be told apart — *holds* the export rather than losing it. Force-quitting the app
/// ends it: nothing survives that.
///
/// **If the app doesn't build after this** with a signing error naming Background GPU Access: open the target's
/// Signing & Capabilities and add the capability there (which registers it for the app's identifier), or delete
/// the key from `Videoza.entitlements` — the export then uses ways 2 and 3 only. None of this has been run.
@MainActor enum VZBackgroundExport {
    nonisolated enum Support: Sendable { case needsNewerSystem, withChip, withoutChip }

    /// What this iPhone offers (asked of the system now, not assumed from the model).
    static var support: Support {
        guard #available(iOS 26.0, *) else { return .needsNewerSystem }
        return BGTaskScheduler.supportedResources.contains(.gpu) ? .withChip : .withoutChip
    }

    /// Ask for a task for this export (from a tap, with the app in front — iOS requires both). Asked with the
    /// chip where it is on offer; if that is refused (the capability missing, say), asked again without.
    static func begin(for job: VEExportJob, title: String) {
        // (Not "active" exactly: the notification question asked just before leaves the app inactive for a moment.)
        guard #available(iOS 26.0, *), UIApplication.shared.applicationState != .background,
              job.systemTask == nil, !job.askedForTask else { return }
        let chip = BGTaskScheduler.supportedResources.contains(.gpu)
        if chip, submit(for: job, title: title, chip: true) { job.askedForTask = true; return }
        job.askedForTask = submit(for: job, title: title, chip: false)
    }

    @available(iOS 26.0, *)
    private static func submit(for job: VEExportJob, title: String, chip: Bool) -> Bool {
        guard let bundle = Bundle.main.bundleIdentifier else { return false }
        // One identifier per request: registering the same one twice is a programming error iOS stops the app for.
        let id = "\(bundle).export.\(UUID().uuidString)"
        job.systemTitle = title
        let registered = BGTaskScheduler.shared.register(forTaskWithIdentifier: id, using: nil) { @Sendable [weak job] task in
            guard let task = task as? BGContinuedProcessingTask else { return }
            task.progress.totalUnitCount = 1000
            // The export is already running; the task is only iOS's leave to keep going. Its end holds the
            // export rather than ending it: nothing is lost, and it carries on when Videoza is opened.
            task.expirationHandler = { [weak job] in
                Task { @MainActor [weak job] in
                    // (Whichever of the job's tasks this is, it is over; only the one in use changes the job.)
                    defer { task.setTaskCompleted(success: false) }
                    guard let job, job.systemTask === task else { return }
                    job.systemTask = nil
                    job.askedForTask = false
                    job.systemTaskChanged(granted: false)
                }
            }
            Task { @MainActor [weak job] in
                // (Nothing left to run on, or another task already serves this export: given straight back.)
                guard let job, job.isRunning, job.systemTask == nil else { task.setTaskCompleted(success: true); return }
                job.systemTask = task
                job.systemTaskChanged(granted: true, chip: chip)
            }
        }
        guard registered else { return false }
        let request = BGContinuedProcessingTaskRequest(identifier: id, title: title, subtitle: "Starting…")
        request.strategy = .fail
        if chip { request.requiredResources = .gpu }
        do { try BGTaskScheduler.shared.submit(request); return true } catch { return false }
    }

    /// iOS ends a task that reports no progress, so every step of the export is passed on — with the time
    /// left, which is what the Lock Screen and the Dynamic Island show under the title.
    static func progress(for job: VEExportJob, fraction: Double, remaining: TimeInterval? = nil) {
        guard #available(iOS 26.0, *), let task = job.systemTask as? BGContinuedProcessingTask else { return }
        task.progress.completedUnitCount = Int64((max(0, min(1, fraction)) * 1000).rounded())
        var line = "\(Int(fraction * 100))%"
        if let remaining, remaining.isFinite, remaining > 1 { line += " · " + VZExportGuess.words(remaining) + " left" }
        task.updateTitle(job.systemTitle, subtitle: line)
    }

    static func end(for job: VEExportJob, success: Bool) {
        guard #available(iOS 26.0, *), let task = job.systemTask as? BGContinuedProcessingTask else { return }
        job.systemTask = nil
        job.askedForTask = false
        task.setTaskCompleted(success: success)
    }
}

/// Whether frames are being drawn on the processor instead of the graphics chip — set only while an export
/// runs on in the background without the chip (see `VZBackgroundExport`), read by the compositor for every
/// export frame.
nonisolated enum VZRenderMode {
    private static let lock = NSLock()
    nonisolated(unsafe) private static var software = false
    nonisolated(unsafe) private static var failed = false
    nonisolated(unsafe) private static var away = false

    /// The app is out of front with an export going on.
    static var isAway: Bool { lock.lock(); defer { lock.unlock() }; return away }
    static func setAway(_ on: Bool) { lock.lock(); away = on; lock.unlock() }

    /// The processor's way has failed, if it was on: turned off, and not tried again in this export. Says
    /// whether it was on (one step, so nothing can turn it off in between and be missed).
    static func failSoftwareIfOn() -> Bool {
        lock.lock(); defer { lock.unlock() }
        guard software else { return false }
        software = false
        failed = true
        return true
    }

    static var isSoftware: Bool { lock.lock(); defer { lock.unlock() }; return software }
    static func setSoftware(_ on: Bool) { lock.lock(); software = on; lock.unlock() }
    /// The processor's way failed once in this export (iOS took the encoder all the same): not tried again.
    static var softwareFailed: Bool {
        get { lock.lock(); defer { lock.unlock() }; return failed }
        set { lock.lock(); failed = newValue; lock.unlock() }
    }
}

/// How fast this iPhone exports — megapixels of video a second — remembered from the exports it has made, so
/// the export sheet can say how long the next one will take (`VZExportGuess`). Kept apart for projects with a
/// retouch that looks at every frame, which are several times slower.
@MainActor enum VZExportPace {
    private static func key(_ retouched: Bool) -> String { retouched ? "videoza.pace.retouched" : "videoza.pace.plain" }

    static func measured(retouched: Bool) -> Double? {
        let v = UserDefaults.standard.double(forKey: key(retouched))
        return v > 1 ? v : nil
    }

    /// One more export's pace, leaning on what was known (a single odd export doesn't swing the guess).
    static func note(_ pace: Double, retouched: Bool) {
        guard pace.isFinite, pace > 1, pace < 5000 else { return }
        let next = measured(retouched: retouched).map { $0 * 0.6 + pace * 0.4 } ?? pace
        UserDefaults.standard.set(next, forKey: key(retouched))
    }
}

/// **The exports under way** — a queue that belongs to the app, not to the editor: an export goes on after its
/// sheet is hidden, after its project is closed, and while another project is being edited; a second one asked
/// for meanwhile waits its turn. Home shows them all (`VZHome`), and a finished one keeps its three ways out
/// there until it is cleared.
@MainActor @Observable final class VZExportCenter {
    static let shared = VZExportCenter()

    struct Item: Identifiable {
        let id: String
        let job: VEExportJob
        let name: String
        /// The project as it was when the export was asked for (what is being exported), and where it lives.
        let project: VEProject
        let package: URL
        let store: VEDriveStore
        let tags: [String]
    }

    private(set) var items: [Item] = []
    @ObservationIgnored private var running: String?

    /// Adds an export and starts it — or leaves it waiting behind the one under way.
    func add(_ job: VEExportJob, project: VEProject, package: URL, store: VEDriveStore, tags: [String]) {
        // (Cancelled while its project was being saved, before it got here: not queued at all.)
        guard job.isRunning else { return }
        let id = UUID().uuidString
        let item = Item(id: id, job: job, name: project.name, project: project, package: package, store: store, tags: tags)
        job.isQueued = true
        // (The id, not the item: the item holds the job, and the job would hold the item for ever.)
        job.onFinish = { [weak self] in self?.finished(id) }
        items.append(item)
        pump()
    }

    private func finished(_ id: String) {
        if running == id { running = nil }
        pump()
    }

    private func pump() {
        guard running == nil, let next = items.first(where: { $0.job.isQueued }) else { return }
        running = next.id
        next.job.start(project: next.project, package: next.package, store: next.store)
    }

    /// The newest export of the project at `package` that is still going, or finished and not yet cleared.
    func item(for package: URL) -> Item? { items.last { $0.package.standardizedFileURL == package.standardizedFileURL } }

    /// Whether anything of the project at `package` is being exported or is waiting to be.
    func isBusy(_ package: URL) -> Bool {
        items.contains { $0.package.standardizedFileURL == package.standardizedFileURL && ($0.job.isRunning || $0.job.isQueued) }
    }

    /// A finished (or cancelled, or failed) export taken off the list. One still going is left.
    func clear(_ id: String) {
        items.removeAll { $0.id == id && !$0.job.isRunning && !$0.job.isQueued }
    }

    func clear(job: VEExportJob) { if let item = items.first(where: { $0.job === job }) { clear(item.id) } }

    func clearFinished() { items.removeAll { !$0.job.isRunning && !$0.job.isQueued } }
}
