import AppKit
import SwiftUI

/// 패널 상태. 파이썬이 update(_:)로 내용을 바꾸고, 패널은 동작을 send로 돌려보낸다.
final class PanelStore: ObservableObject {
    @Published var payload: PanelPayload = .empty
    @Published var page: Page = .main
    @Published var expanded: Set<String> {
        didSet { defaults.set(Array(expanded), forKey: Self.expandedKey) }
    }
    /// 패널을 열 때마다 바뀐다. 막대가 0에서 차오르는 애니메이션을 다시 시작하는 신호.
    @Published var appearToken = 0

    enum Page { case main, settings }

    var send: (PanelAction) -> Void = { _ in }

    private let defaults = UserDefaults(suiteName: "com.usage-tracker.panel") ?? .standard
    private static let expandedKey = "expandedCards"

    init() {
        expanded = Set(defaults.stringArray(forKey: Self.expandedKey) ?? [])
    }

    /// 맨 위 요약이 이미 보여 주는 소진 알림이면 카드 안에서는 다시 쓰지 않는다.
    func inSummary(_ note: Note) -> Bool {
        guard note.kind == "alert", let summary = payload.summary, summary.level == .red else { return false }
        let head = note.text.components(separatedBy: " · ").first ?? note.text
        return summary.text.hasSuffix(head)
    }

    func toggleExpanded(_ id: String) {
        if expanded.contains(id) { expanded.remove(id) } else { expanded.insert(id) }
    }
}

/// 파이썬에서 쓰는 진입점(ObjC 이름 UsagePanelHost).
///   host = UsagePanelHost.alloc().init()
///   popover.setContentViewController_(host.viewController())
///   host.setActionTarget_(bridge)   # bridge.panelAction_(json)
///   host.update_(json)
@objc(UsagePanelHost)
public final class UsagePanelHost: NSObject {
    private let store = PanelStore()
    private lazy var hosting: NSHostingController<PanelRoot> = {
        let controller = NSHostingController(rootView: PanelRoot(store: store))
        controller.sizingOptions = [.preferredContentSize]
        return controller
    }()
    private var target: NSObject?

    @objc public override init() {
        super.init()
        store.send = { [weak self] action in self?.dispatch(action) }
    }

    @objc public func viewController() -> NSViewController { hosting }

    @objc public func setActionTarget(_ target: NSObject?) {
        self.target = target
    }

    /// JSON을 읽어 화면을 바꾼다. 읽지 못하면 false(파이썬이 예전 패널로 돌아간다).
    @objc public func update(_ json: String) -> Bool {
        do {
            let payload = try JSONDecoder().decode(PanelPayload.self, from: Data(json.utf8))
            if payload != store.payload {
                withAnimation(.smooth(duration: 0.35)) { store.payload = payload }
            }
            return true
        } catch {
            NSLog("[usage-tracker] 패널 데이터 해석 실패: %@", String(describing: error))
            return false
        }
    }

    @objc public func panelWillShow() {
        store.page = .main
        store.appearToken += 1
    }

    /// 열려 있는 페이지 바꾸기("main" | "settings"). 기본 메뉴의 「설정」에서도 쓴다.
    @objc public func showPage(_ name: String) {
        store.page = name == "settings" ? .settings : .main
    }

    @objc public func panelDidClose() {
        store.page = .main
    }

    private func dispatch(_ action: PanelAction) {
        guard let target else { return }
        let selector = NSSelectorFromString("panelAction:")
        guard target.responds(to: selector) else { return }
        target.perform(selector, with: action.json as NSString)
    }
}
