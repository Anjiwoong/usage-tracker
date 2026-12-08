import Foundation

/// 파이썬(panel_payload.py)이 보내는 JSON. 문구·판단은 모두 파이썬이 정하고, 여기서는 그리기만 한다.
struct PanelPayload: Decodable, Equatable {
    var subtitle: String
    var refreshing: Bool
    var summary: Summary?
    var cards: [Card]
    var notes: [Note]
    var settings: Settings

    static let empty = PanelPayload(
        subtitle: "", refreshing: false, summary: nil, cards: [], notes: [],
        settings: Settings(menubar: [], info: [])
    )
}

enum Level: String, Decodable, Equatable {
    case green, yellow, red, none

    init(from decoder: Decoder) throws {
        let raw = try? decoder.singleValueContainer().decode(String.self)
        self = Level(rawValue: raw ?? "") ?? .none
    }
}

struct Summary: Decodable, Equatable {
    var text: String
    var detail: String?
    var level: Level
}

struct Card: Decodable, Identifiable, Equatable {
    var id: String
    var name: String
    var plan: String?
    var icon: String?
    var badge: String?
    var status: String
    var dimmed: Bool
    var account: String?
    var groups: [UsageGroup]
    var notes: [Note]
}

struct UsageGroup: Decodable, Identifiable, Equatable {
    var id: String  // 서비스 키
    var label: String?
    var menubarOn: Bool
    var canToggle: Bool
    var windows: [Window]
    var notes: [Note]
}

struct Window: Decodable, Identifiable, Equatable {
    var id: String
    var label: String
    var kind: String  // value | missing | expired
    var percent: Double?
    var display: String
    var level: Level
    var relative: String
    var absolute: String

    var hasValue: Bool { kind == "value" && percent != nil }
    var fraction: Double { min(max((percent ?? 0) / 100, 0), 1) }
}

struct Note: Decodable, Identifiable, Equatable {
    var kind: String  // alert | error | info
    var text: String
    var level: Level?

    var id: String { kind + "|" + text }

    var important: Bool { kind != "info" }
}

struct Settings: Decodable, Equatable {
    var menubar: [MenubarChoice]
    var info: [String]
}

struct MenubarChoice: Decodable, Identifiable, Equatable {
    var service: String
    var name: String
    var on: Bool
    var canToggle: Bool
    var unavailable: Bool

    var id: String { service }
}

/// 패널 → 파이썬으로 보내는 동작.
enum PanelAction {
    case refresh
    case toggleMenubar(String)
    case testNotification
    case quit
    case close

    var json: String {
        let object: [String: String]
        switch self {
        case .refresh: object = ["type": "refresh"]
        case .toggleMenubar(let service): object = ["type": "toggleMenubar", "service": service]
        case .testNotification: object = ["type": "testNotification"]
        case .quit: object = ["type": "quit"]
        case .close: object = ["type": "close"]
        }
        let data = (try? JSONSerialization.data(withJSONObject: object)) ?? Data("{}".utf8)
        return String(decoding: data, as: UTF8.self)
    }
}
