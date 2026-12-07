import CryptoKit
import EventKit
import Foundation

enum OrganizerKind: String, Codable, Sendable {
    case reminders
    case calendar

    var entity: EKEntityType { self == .reminders ? .reminder : .event }
}

struct OrganizerBody: Codable, Equatable, Sendable {
    var title: String
    var notes: String
    var start: Int64?
    var end: Int64?
    var dueAt: Int64?
    var allDay: Bool?
    var completed: Bool?
}

struct NativeItem: Codable, Sendable {
    let id: String
    let marker: String?
    let revision: String
    let body: OrganizerBody
}

struct Mutation: Decodable {
    let localId: String
    let nativeId: String?
    let expected: String?
    let body: OrganizerBody?
}

struct OrganizerRequest: Decodable {
    enum Action: String, Decodable { case status, authorize, snapshot, apply }
    let action: Action
    let kind: OrganizerKind
    let calendarId: String?
    let start: Int64?
    let end: Int64?
    let mutations: [Mutation]?
}

struct OrganizerTarget: Encodable {
    let id: String
    let title: String
    let source: String
}

struct MutationResult: Encodable {
    let localId: String
    let item: NativeItem?
    let conflict: Bool
}

struct OrganizerReply: Encodable {
    let status: String
    var targets: [OrganizerTarget]?
    var items: [NativeItem]?
    var results: [MutationResult]?
    var error: String?
}

enum OrganizerError: Error {
    case input
    case target
    case fetch
    case limit

    var message: String {
        switch self {
        case .input: "同步请求无效。"
        case .target: "所选列表或日历不可用。"
        case .fetch: "无法读取所选列表或日历。"
        case .limit: "所选数据过多，请缩小范围后重试。"
        }
    }
}

private func timestamp(_ date: Date?) -> Int64? {
    date.map { Int64(($0.timeIntervalSince1970 * 1_000).rounded()) }
}

private func date(_ value: Int64?) -> Date? {
    value.map { Date(timeIntervalSince1970: TimeInterval($0) / 1_000) }
}

private func snapshot(_ item: EKCalendarItem) -> NativeItem? {
    if item.hasRecurrenceRules { return nil }
    var body = OrganizerBody(title: item.title ?? "", notes: item.notes ?? "")
    if let event = item as? EKEvent {
        body.start = timestamp(event.startDate)
        body.end = timestamp(event.endDate)
        body.allDay = event.isAllDay
    } else if let reminder = item as? EKReminder {
        body.completed = reminder.isCompleted
        body.dueAt = timestamp(reminder.dueDateComponents?.date)
    } else {
        return nil
    }
    guard !body.title.isEmpty, body.title.count <= 200, body.notes.count <= 20_000 else { return nil }
    let encoder = JSONEncoder()
    encoder.outputFormatting = .sortedKeys
    guard let data = try? encoder.encode(body) else { return nil }
    let revision = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    let marker = item.url.flatMap { url -> String? in
        guard url.scheme == "uikana", url.host == "organizer" else { return nil }
        return url.lastPathComponent
    }
    return NativeItem(id: item.calendarItemIdentifier, marker: marker, revision: revision, body: body)
}

@MainActor
struct Organizer {
    let store = EKEventStore()

    func status(for kind: OrganizerKind) -> String {
        let value = EKEventStore.authorizationStatus(for: kind.entity)
        if #available(macOS 14, *) {
            if value == .fullAccess { return "granted" }
        } else if value == .authorized {
            return "granted"
        }
        return value == .notDetermined ? "notDetermined" : "denied"
    }

    func authorize(_ kind: OrganizerKind) async throws {
        _ = try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Bool, Error>) in
            let complete: EKEventStoreRequestAccessCompletionHandler = { granted, error in
                if let error { continuation.resume(throwing: error) }
                else { continuation.resume(returning: granted) }
            }
            if #available(macOS 14, *) {
                switch kind {
                case .reminders: store.requestFullAccessToReminders(completion: complete)
                case .calendar: store.requestFullAccessToEvents(completion: complete)
                }
            } else {
                store.requestAccess(to: kind.entity, completion: complete)
            }
        }
    }

    func items(in target: EKCalendar, request: OrganizerRequest) async throws -> [NativeItem] {
        let items: [NativeItem]
        switch request.kind {
        case .reminders:
            let predicate = store.predicateForReminders(in: [target])
            items = try await withCheckedThrowingContinuation { continuation in
                _ = store.fetchReminders(matching: predicate) { values in
                    guard let values else { return continuation.resume(throwing: OrganizerError.fetch) }
                    continuation.resume(returning: values.compactMap(snapshot))
                }
            }
        case .calendar:
            guard let start = date(request.start), let end = date(request.end), end > start else {
                throw OrganizerError.input
            }
            let predicate = store.predicateForEvents(withStart: start, end: end, calendars: [target])
            items = store.events(matching: predicate).compactMap(snapshot)
        }
        if items.count > 512 { throw OrganizerError.limit }
        return items
    }

    func mutate(_ change: Mutation, kind: OrganizerKind, target: EKCalendar, current: [NativeItem]) throws -> MutationResult {
        let existing = current.first { item in
            change.nativeId.map { item.id == $0 } ?? (item.marker == change.localId)
        }
        if let existing, change.nativeId == nil {
            return MutationResult(localId: change.localId, item: existing, conflict: existing.body != change.body)
        }
        if existing?.revision != change.expected || (change.nativeId != nil && existing == nil) {
            return MutationResult(localId: change.localId, item: nil, conflict: true)
        }
        let item: EKCalendarItem
        if let existing {
            guard let stored = store.calendarItem(withIdentifier: existing.id),
                  stored.calendar.calendarIdentifier == target.calendarIdentifier,
                  snapshot(stored)?.revision == change.expected else {
                return MutationResult(localId: change.localId, item: nil, conflict: true)
            }
            item = stored
        } else {
            switch kind {
            case .reminders: item = EKReminder(eventStore: store)
            case .calendar: item = EKEvent(eventStore: store)
            }
            item.calendar = target
            item.url = URL(string: "uikana://organizer/\(change.localId)")
        }
        if let body = change.body {
            item.title = body.title
            item.notes = body.notes
            if let reminder = item as? EKReminder {
                reminder.isCompleted = body.completed ?? false
                reminder.dueDateComponents = date(body.dueAt).map {
                    Calendar.current.dateComponents([.calendar, .timeZone, .year, .month, .day, .hour, .minute, .second], from: $0)
                }
                try store.save(reminder, commit: true)
            } else if let event = item as? EKEvent,
                      let start = date(body.start), let end = date(body.end), end > start {
                event.startDate = start
                event.endDate = end
                event.isAllDay = body.allDay ?? false
                try store.save(event, span: .thisEvent, commit: true)
            } else {
                throw OrganizerError.input
            }
            return MutationResult(localId: change.localId, item: snapshot(item), conflict: false)
        }
        if let reminder = item as? EKReminder {
            try store.remove(reminder, commit: true)
        } else if let event = item as? EKEvent {
            try store.remove(event, span: .thisEvent, commit: true)
        }
        return MutationResult(localId: change.localId, item: nil, conflict: false)
    }

    func handle(_ request: OrganizerRequest) async throws -> OrganizerReply {
        if request.action == .authorize {
            try await authorize(request.kind)
        }
        let access = status(for: request.kind)
        guard access == "granted" else { return OrganizerReply(status: access) }
        let targets = store.calendars(for: request.kind.entity).filter(\.allowsContentModifications)
        switch request.action {
        case .status, .authorize:
            return OrganizerReply(status: access, targets: targets.map {
                OrganizerTarget(id: $0.calendarIdentifier, title: $0.title, source: $0.source.title)
            })
        case .snapshot, .apply:
            guard let target = targets.first(where: { $0.calendarIdentifier == request.calendarId }) else {
                throw OrganizerError.target
            }
            let before = try await items(in: target, request: request)
            if request.action == .snapshot { return OrganizerReply(status: access, items: before) }
            let changes = request.mutations ?? []
            guard changes.count <= 64, Set(changes.map(\.localId)).count == changes.count else {
                throw OrganizerError.limit
            }
            return OrganizerReply(status: access, results: try changes.map {
                try mutate($0, kind: request.kind, target: target, current: before)
            })
        }
    }
}

@main
struct OrganizerBridge {
    @MainActor static func main() async {
        let reply: OrganizerReply
        do {
            let incoming = FileHandle.standardInput.readDataToEndOfFile()
            guard incoming.count <= 2_097_152 else { throw OrganizerError.limit }
            let request = try JSONDecoder().decode(OrganizerRequest.self, from: incoming)
            reply = try await Organizer().handle(request)
        } catch {
            reply = OrganizerReply(status: "error", error: (error as? OrganizerError)?.message ?? "macOS 日程服务无法完成操作。")
        }
        if let data = try? JSONEncoder().encode(reply) { FileHandle.standardOutput.write(data) }
    }
}
