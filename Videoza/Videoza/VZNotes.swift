import Foundation

/// What a project remembers about where its videos came from — kept in the document's `extra` (key `vz`),
/// beside the edit rather than in it, so no edit, undo or redo can lose it.
///
/// Per source: the tags it carried in Photo Browser and where it was on the drive. Per project: the folder the
/// videos were sent from (where the finished video is offered first) and the drive folder's marker.
/// The finished video's tags are **every used source's tags, joined** (`tags(of:)`), plus what the person adds
/// in the export sheet.
nonisolated enum VZNotes {
    nonisolated struct Source: Sendable, Equatable {
        var tags: [String] = []
        var origin: String?
    }

    static func sources(of project: VEProject) -> [String: Source] {
        guard case .object(let vz)? = project.extra["vz"], case .object(let map)? = vz["sources"] else { return [:] }
        var out: [String: Source] = [:]
        for (id, value) in map {
            guard case .object(let o) = value else { continue }
            var s = Source()
            if case .array(let list)? = o["tags"] {
                s.tags = list.compactMap { if case .string(let t) = $0 { return t } else { return nil } }
            }
            if case .string(let origin)? = o["origin"] { s.origin = origin }
            out[id] = s
        }
        return out
    }

    static func string(_ key: String, of project: VEProject) -> String? {
        guard case .object(let vz)? = project.extra["vz"], case .string(let s)? = vz[key] else { return nil }
        return s
    }
    static func folderRel(of project: VEProject) -> String? { string("folderRel", of: project) }
    static func extraTags(of project: VEProject) -> [String] {
        guard case .object(let vz)? = project.extra["vz"], case .array(let list)? = vz["extraTags"] else { return [] }
        return list.compactMap { if case .string(let t) = $0 { return t } else { return nil } }
    }

    /// The media the timeline uses, in the order it first appears.
    static func usedMedia(of project: VEProject) -> [String] {
        var seen = Set<String>()
        var out: [String] = []
        for id in project.tracks.main.map(\.mediaId) + project.tracks.audio.flatMap({ $0 }).map(\.mediaId)
        where seen.insert(id).inserted { out.append(id) }
        return out
    }

    /// Every used source's tags, each once.
    static func tags(of project: VEProject) -> [String] {
        let notes = sources(of: project)
        return VideozaLink.union(usedMedia(of: project).map { notes[$0]?.tags ?? [] })
    }

    /// Where the used sources were on the drive (those that came from Photo Browser).
    static func origins(of project: VEProject) -> [String] {
        let notes = sources(of: project)
        return usedMedia(of: project).compactMap { notes[$0]?.origin }
    }

    // MARK: An AI video's references

    /// The media Photo Browser sent as **references for a new AI video** (Create AI Video), in the order they
    /// were sent — the project's media that AI Director offers as its references. Empty for any other project.
    static func aiReferences(of project: VEProject) -> [String] {
        guard case .object(let vz)? = project.extra["vz"], case .array(let list)? = vz["aiReferences"] else { return [] }
        return list.compactMap { if case .string(let id) = $0 { return id } else { return nil } }
    }

    /// The tags a video AI Director made should carry: those of the media it was made from — the clip it
    /// changed (`mediaID`), else the project's references — each once.
    static func aiTags(of project: VEProject, mediaID: String?) -> [String] {
        let notes = sources(of: project)
        let from = mediaID.map { [$0] } ?? aiReferences(of: project)
        return VideozaLink.union(from.map { notes[$0]?.tags ?? [] })
    }

    /// …and where that media was on the drive.
    static func aiOrigins(of project: VEProject, mediaID: String?) -> [String] {
        let notes = sources(of: project)
        return (mediaID.map { [$0] } ?? aiReferences(of: project)).compactMap { notes[$0]?.origin }
    }

    static func setAIReferences(_ ids: [String], in extra: inout [String: JSONValue]) {
        var vz: [String: JSONValue] = [:]
        if case .object(let had)? = extra["vz"] { vz = had }
        vz["aiReferences"] = .array(ids.map { .string($0) })
        extra["vz"] = .object(vz)
    }

    /// Which source each handed-over item became, with its tags and place.
    ///
    /// `timeline` — the media of the clips the import laid down, in order — settles it when there is one clip per
    /// item (the usual case). Otherwise an item is matched by the file it became (`refs`), else by its name
    /// among the sources not yet spoken for. Two items that are the same bytes become **one** source (the import
    /// recognises a file it already has): that source carries both items' tags.
    static func sources(for items: [VideozaLink.Item], refs: [String?], names: [String], media: [VEMediaSource],
                        timeline: [String]) -> [String: Source] {
        var out: [String: Source] = [:]
        func give(_ id: String, _ item: VideozaLink.Item) {
            if let had = out[id] {
                out[id] = Source(tags: VideozaLink.union([had.tags, item.tags]), origin: had.origin ?? item.rel)
            } else {
                out[id] = Source(tags: item.tags, origin: item.rel)
            }
        }
        if timeline.count == items.count, !items.isEmpty {
            for (id, item) in zip(timeline, items) { give(id, item) }
            return out
        }
        for (i, item) in items.enumerated() {
            let ref = i < refs.count ? refs[i] : nil
            let name = i < names.count ? names[i] : item.name
            if let ref, let source = media.first(where: { $0.path == ref }) { give(source.id, item); continue }
            if let source = media.first(where: { $0.originalName == name && out[$0.id] == nil }) { give(source.id, item) }
        }
        return out
    }

    // MARK: Writing (into a document's `extra`)

    static func note(_ sources: [String: Source], folderRel: String?, marker: String?, in extra: inout [String: JSONValue]) {
        var vz: [String: JSONValue] = [:]
        if case .object(let had)? = extra["vz"] { vz = had }
        var map: [String: JSONValue] = [:]
        if case .object(let had)? = vz["sources"] { map = had }
        for (id, s) in sources {
            var o: [String: JSONValue] = ["tags": .array(s.tags.map { .string($0) })]
            if let origin = s.origin { o["origin"] = .string(origin) }
            map[id] = .object(o)
        }
        vz["sources"] = .object(map)
        if let folderRel, vz["folderRel"] == nil { vz["folderRel"] = .string(folderRel) }
        if let marker { vz["marker"] = .string(marker) }
        extra["vz"] = .object(vz)
    }

    static func setExtraTags(_ tags: [String], in extra: inout [String: JSONValue]) {
        var vz: [String: JSONValue] = [:]
        if case .object(let had)? = extra["vz"] { vz = had }
        vz["extraTags"] = .array(tags.map { .string($0) })
        extra["vz"] = .object(vz)
    }
}
