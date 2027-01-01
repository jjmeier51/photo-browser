import Foundation
import UIKit
import BackgroundTasks

/// Asking iOS to let an export run on with Videoza out of sight.
///
/// From iOS 26 an app can ask for a *continued processing task* for work the person has just started: iOS shows
/// its progress on the Lock Screen and in the Dynamic Island, and lets it run on. But drawing video needs the
/// graphics chip, and iOS gives the chip to a background task only on devices that allow it
/// (`BGTaskScheduler.supportedResources` says which) **and** only to an app built with the "Background GPU
/// Access" capability (entitlement `com.apple.developer.background-tasks.continued-processing.gpu`). As far as
/// developers have reported, no iPhone allowed it when this was written; some iPads do.
///
/// So this asks only where the chip is on offer, and the export never depends on the answer: without it — on an
/// iPhone, on iOS 17–25, when iOS refuses, when the capability hasn't been added — the export is held when the
/// app leaves the front and carries on when it is back (`VEExportJob.resignedActive`, `VEExportService`).
///
/// The capability is **not** in `Videoza.entitlements`: an entitlement the signing profile doesn't carry stops
/// the app from building. To try it on a device that offers the chip, add the capability in Xcode (Signing &
/// Capabilities ▸ + ▸ Background GPU Access). The task's identifier pattern is in `Config/Info.plist`
/// (`BGTaskSchedulerPermittedIdentifiers`). None of this has been run.
@MainActor enum VZBackgroundExport {
    /// Ask for a task for this export (from a tap, with the app in front — iOS requires both).
    static func begin(for job: VEExportJob, title: String) {
        guard #available(iOS 26.0, *) else { return }
        guard BGTaskScheduler.supportedResources.contains(.gpu), let bundle = Bundle.main.bundleIdentifier else { return }
        // One identifier per export: registering the same one twice is a programming error iOS stops the app for.
        let id = "\(bundle).export.\(UUID().uuidString)"
        job.systemTitle = title
        let registered = BGTaskScheduler.shared.register(forTaskWithIdentifier: id, using: nil) { @Sendable [weak job] task in
            guard let task = task as? BGContinuedProcessingTask else { return }
            task.progress.totalUnitCount = 1000
            // The export is already running; the task is only iOS's leave to keep going. Its end — the person
            // stopping it from the Lock Screen, or iOS taking it back; the two can't be told apart — holds the
            // export rather than ending it: nothing is lost, and it carries on when Videoza is opened.
            task.expirationHandler = { [weak job] in
                Task { @MainActor [weak job] in
                    guard let job, job.systemTask === task else { return }
                    job.systemTask = nil
                    job.systemTaskChanged(granted: false)
                    task.setTaskCompleted(success: false)
                }
            }
            Task { @MainActor [weak job] in
                guard let job, job.isRunning else { task.setTaskCompleted(success: true); return }
                job.systemTask = task
                job.systemTaskChanged(granted: true)
            }
        }
        guard registered else { return }
        let request = BGContinuedProcessingTaskRequest(identifier: id, title: title, subtitle: "Starting…")
        request.strategy = .fail
        request.requiredResources = .gpu
        try? BGTaskScheduler.shared.submit(request)
    }

    /// iOS ends a task that reports no progress, so every step of the export is passed on.
    static func progress(for job: VEExportJob, fraction: Double) {
        guard #available(iOS 26.0, *), let task = job.systemTask as? BGContinuedProcessingTask else { return }
        task.progress.completedUnitCount = Int64((max(0, min(1, fraction)) * 1000).rounded())
        task.updateTitle(job.systemTitle, subtitle: "\(Int(fraction * 100))%")
    }

    static func end(for job: VEExportJob, success: Bool) {
        guard #available(iOS 26.0, *), let task = job.systemTask as? BGContinuedProcessingTask else { return }
        job.systemTask = nil
        task.setTaskCompleted(success: success)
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
