import Foundation
import CoreImage
import CoreGraphics
import CoreVideo
import Vision

/// **Finding the body, better.** The photo editor's finder (`BodyPose.detect`) asks Vision once, on the whole
/// frame, and takes the first body Vision lists. That is right for a photo of one person standing near; in a
/// video it goes wrong in four ways, each put right here:
///
/// 1. **Which person.** With more than one in the frame Vision's first is no one in particular, and can be a
///    different one from frame to frame — the shaping jumped between people. Every body found is weighed — how
///    much of it is seen, how sure each joint is, how large it is, how near the middle — and, once there is a
///    body from the frame before, **the one nearest to that** is kept to.
/// 2. **A small or distant person.** Vision looks at a fixed, modest size; someone who fills a fifth of the
///    frame is a few dozen pixels tall to it, and their joints come out vague. So when the body found is small
///    in the frame it is **looked at again close up** — the frame cut to that person, a quarter again as wide,
///    drawn at the finder's full size — and the closer look is used where it is the surer.
/// 3. **A joint that drops out** — a wrist behind a hip, an ankle cut off by the frame's edge for a moment. The
///    photo editor's sliders do nothing for a limb with a joint missing, so a leg's shaping blinked off. A joint
///    not found is **carried over from the frame before**, moved along with the rest of the body.
/// 4. **Trembling and lag.** Landmarks from one frame to the next were blended evenly: enough to shimmer on a
///    still body, and enough to trail a fast one. Each joint is now steadied by how far it has moved.
///
/// All of it is Vision's own body-pose request and arithmetic on its answers — no model of Videoza's own. It
/// cannot find a body Vision cannot: someone turned fully away, mostly hidden, or very small stays not found.
nonisolated enum VZBodyFinder {
    /// One of Vision's bodies, as the editor's landmarks (top-left fractions of the frame it was looked for
    /// in) with how sure each joint is.
    nonisolated private struct Candidate {
        var marks = BodyLandmarks()
        var sure: [Float] = []
        /// The box round the joints found (fractions; y from the top).
        var box = CGRect.null
        var score = 0.0
        var count: Int { sure.filter { $0 >= VZBodyFinder.seen }.count }
        var mean: Double { sure.isEmpty ? 0 : Double(sure.reduce(0, +)) / Double(sure.count) }
    }

    /// A joint counts as found from here up.
    static let seen: Float = 0.2

    /// For how many frames running a joint that isn't found may be carried over (about a third of a second):
    /// long enough to bridge a wrist passing behind a hip, not so long that a limb which has left the picture
    /// goes on being shaped where it used to be.
    static let mostCarried = 10

    nonisolated(unsafe) private static let joints: [(VNHumanBodyPoseObservation.JointName, WritableKeyPath<BodyLandmarks, CGPoint?>)] = [
        (.nose, \.nose),
        (.leftShoulder, \.shoulderL), (.rightShoulder, \.shoulderR),
        (.leftElbow, \.elbowL), (.rightElbow, \.elbowR),
        (.leftWrist, \.wristL), (.rightWrist, \.wristR),
        (.leftHip, \.hipL), (.rightHip, \.hipR),
        (.leftKnee, \.kneeL), (.rightKnee, \.kneeR),
        (.leftAnkle, \.ankleL), (.rightAnkle, \.ankleR),
    ]

    /// The body in `small` (the frame, drawn small for the lookers) — see the four points above. `whole` is the
    /// same frame at the size it is being worked on (origin at 0, 0), for the closer look; `before` the body of
    /// the frame just before, when there was one.
    /// `carried` says, joint by joint, for how many frames running each has been carried over (empty: none).
    static func find(in small: CIImage, whole: CIImage, before: BodyLandmarks?, carried: [Int] = [])
        -> (marks: BodyLandmarks, carried: [Int])? {
        let found = bodies(in: small)
        guard var best = choose(found, before: before) else {
            return nil
        }
        // A closer look at a person who is small in the frame.
        if max(best.box.height, best.box.width * 1.6) < 0.45, let closer = closeUp(of: best, in: whole) {
            if closer.count > best.count || (closer.count == best.count && closer.mean > best.mean + 0.03) {
                best = closer
            } else {
                // Joint by joint: whichever look was the surer of each.
                for (i, joint) in joints.enumerated() where i < closer.sure.count && i < best.sure.count && closer.sure[i] > best.sure[i] + 0.1 {
                    best.marks[keyPath: joint.1] = closer.marks[keyPath: joint.1]
                    best.sure[i] = closer.sure[i]
                }
            }
        }
        // Joints that dropped out, carried over from the frame before — moved by as much as the body has —
        // for a few frames, no more.
        var runs = [Int](repeating: 0, count: joints.count)
        if let before {
            let shift = drift(from: before, to: best.marks)
            for (i, joint) in joints.enumerated() where best.marks[keyPath: joint.1] == nil {
                let soFar = i < carried.count ? carried[i] : 0
                guard soFar < mostCarried, let was = before[keyPath: joint.1] else { continue }
                let p = CGPoint(x: was.x + shift.x, y: was.y + shift.y)
                if p.x > -0.1, p.x < 1.1, p.y > -0.1, p.y < 1.1 {
                    best.marks[keyPath: joint.1] = p
                    runs[i] = soFar + 1
                }
            }
        }
        return (best.marks, runs)
    }

    /// Every body Vision finds in `image`.
    private static func bodies(in image: CIImage) -> [Candidate] {
        let request = VNDetectHumanBodyPoseRequest()
        let handler = VNImageRequestHandler(ciImage: image, options: [:])
        guard (try? handler.perform([request])) != nil, let results = request.results else { return [] }
        return results.compactMap { candidate($0) }
    }

    private static func candidate(_ body: VNHumanBodyPoseObservation) -> Candidate? {
        guard let points = try? body.recognizedPoints(.all) else { return nil }
        var c = Candidate()
        var minX = 1.0, minY = 1.0, maxX = 0.0, maxY = 0.0
        for joint in joints {
            guard let p = points[joint.0], p.confidence >= seen else { c.sure.append(0); continue }
            // (Vision counts from the bottom left; the editor's landmarks from the top left.)
            let at = CGPoint(x: p.location.x, y: 1 - p.location.y)
            c.marks[keyPath: joint.1] = at
            c.sure.append(p.confidence)
            minX = min(minX, Double(at.x)); maxX = max(maxX, Double(at.x))
            minY = min(minY, Double(at.y)); maxY = max(maxY, Double(at.y))
        }
        // (A body is something with two of its shoulders and hips found.)
        let trunk = [c.marks.shoulderL, c.marks.shoulderR, c.marks.hipL, c.marks.hipR].compactMap { $0 }.count
        // (A head-and-shoulders shot is a body too: the shoulders are what the neck and shoulder sliders need.)
        guard trunk >= 2, c.count >= 3 || (c.marks.shoulderL != nil && c.marks.shoulderR != nil) else { return nil }
        c.box = CGRect(x: minX, y: minY, width: max(0.01, maxX - minX), height: max(0.01, maxY - minY))
        // How good a subject: sure of its joints, most of it seen, large, and not at the very edge.
        let size = Double(c.box.height) * 0.7 + Double(c.box.width) * 0.3
        let centred = 1 - min(1, abs(Double(c.box.midX) - 0.5) * 1.2)
        c.score = c.mean * (0.4 + 0.6 * Double(c.count) / Double(joints.count)) * (0.25 + size) * (0.6 + 0.4 * centred)
        return c
    }

    /// The one to shape: the body the frame before had, when one of these is clearly it; else the best subject.
    private static func choose(_ found: [Candidate], before: BodyLandmarks?) -> Candidate? {
        guard !found.isEmpty else { return nil }
        if let before, let was = centre(of: before) {
            let near = found.compactMap { c -> (Candidate, Double)? in
                guard let now = centre(of: c.marks) else { return nil }
                return (c, Double(hypot(now.x - was.x, now.y - was.y)))
            }.min { $0.1 < $1.1 }
            // (Within a fifth of the frame of where they were: further than that and it is someone else, or a cut.)
            if let near, near.1 < 0.2 { return near.0 }
        }
        return found.max { $0.score < $1.score }
    }

    /// The same person looked for again in the frame cut to them.
    private static func closeUp(of body: Candidate, in whole: CIImage) -> Candidate? {
        let e = whole.extent
        guard e.width >= 64, e.height >= 64, !e.isInfinite else { return nil }
        // Their box, a quarter again as large each way (joints aren't the body's edge), in the frame's pixels.
        let grown = body.box.insetBy(dx: -body.box.width * 0.3 - 0.03, dy: -body.box.height * 0.22 - 0.03)
            .intersection(CGRect(x: 0, y: 0, width: 1, height: 1))
        guard grown.width > 0.05, grown.height > 0.05, grown.width < 0.98 || grown.height < 0.98 else { return nil }
        let cut = CGRect(x: e.minX + grown.minX * e.width, y: e.minY + (1 - grown.maxY) * e.height,
                         width: grown.width * e.width, height: grown.height * e.height).integral
        let k = min(3, 720 / max(cut.width, cut.height))          // (never blown up past three times)
        guard k > 0, cut.width * k >= 48, cut.height * k >= 48 else { return nil }
        let close = whole.cropped(to: cut)
            .transformed(by: CGAffineTransform(translationX: -cut.minX, y: -cut.minY))
            .transformed(by: CGAffineTransform(scaleX: k, y: k))
        // Drawn once into a buffer of its own (as the whole frame is for the other lookers).
        guard let buffer = VZAnalyzer.drawn(close) else { return nil }
        // In the cut, they are the body nearest its middle.
        let inCut = bodies(in: CIImage(cvPixelBuffer: buffer))
        guard var closer = inCut.min(by: { a, b in
            hypot(a.box.midX - 0.5, a.box.midY - 0.5) < hypot(b.box.midX - 0.5, b.box.midY - 0.5)
        }) else { return nil }
        // Back to fractions of the whole frame.
        func back(_ p: CGPoint) -> CGPoint { CGPoint(x: grown.minX + p.x * grown.width, y: grown.minY + p.y * grown.height) }
        for joint in joints { if let p = closer.marks[keyPath: joint.1] { closer.marks[keyPath: joint.1] = back(p) } }
        closer.box = CGRect(x: grown.minX + closer.box.minX * grown.width, y: grown.minY + closer.box.minY * grown.height,
                            width: closer.box.width * grown.width, height: closer.box.height * grown.height)
        // (It must still be the same person: its middle within their first box.)
        guard body.box.insetBy(dx: -0.05, dy: -0.05).contains(CGPoint(x: closer.box.midX, y: closer.box.midY)) else { return nil }
        return closer
    }

    /// The middle of a body's trunk (its shoulders and hips; whatever of them there is).
    static func centre(of m: BodyLandmarks) -> CGPoint? {
        let trunk = [m.shoulderL, m.shoulderR, m.hipL, m.hipR].compactMap { $0 }
        guard !trunk.isEmpty else { return nil }
        return CGPoint(x: trunk.reduce(0) { $0 + $1.x } / CGFloat(trunk.count), y: trunk.reduce(0) { $0 + $1.y } / CGFloat(trunk.count))
    }

    /// How far the body as a whole has moved between two frames (by its trunk).
    /// — by the shoulders and hips found in *both*: were it the middle of whichever are found in each, a
    /// frame that lost the hips would seem to have jumped up half a body, and what is carried over with it.
    private static func drift(from a: BodyLandmarks, to b: BodyLandmarks) -> CGPoint {
        let trunk: [KeyPath<BodyLandmarks, CGPoint?>] = [\.shoulderL, \.shoulderR, \.hipL, \.hipR]
        var dx: CGFloat = 0, dy: CGFloat = 0, n: CGFloat = 0
        for joint in trunk {
            if let was = a[keyPath: joint], let now = b[keyPath: joint] { dx += now.x - was.x; dy += now.y - was.y; n += 1 }
        }
        return n > 0 ? CGPoint(x: dx / n, y: dy / n) : .zero
    }

    /// `fresh` steadied on `before`, joint by joint: a joint that has moved less than about one part in a
    /// hundred of the frame mostly stays where it was; one that has moved four parts in a hundred or more is
    /// taken as found.
    static func steadied(_ fresh: BodyLandmarks?, on before: BodyLandmarks?) -> BodyLandmarks? {
        guard var out = fresh else { return nil }
        guard let before else { return out }
        for joint in joints {
            guard let now = out[keyPath: joint.1], let was = before[keyPath: joint.1] else { continue }
            let moved = Double(hypot(now.x - was.x, now.y - was.y))
            let follow = max(0.3, min(1, 0.3 + (moved - 0.008) / 0.032 * 0.7))
            out[keyPath: joint.1] = CGPoint(x: was.x + (now.x - was.x) * follow, y: was.y + (now.y - was.y) * follow)
        }
        return out
    }
}
