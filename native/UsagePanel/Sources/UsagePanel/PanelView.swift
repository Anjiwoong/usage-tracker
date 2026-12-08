import AppKit
import SwiftUI

let panelWidth: CGFloat = 340

struct PanelRoot: View {
    @ObservedObject var store: PanelStore
    @State private var contentHeight: CGFloat = 360

    private var maxHeight: CGFloat {
        let screen = NSScreen.main?.visibleFrame.height ?? 900
        return max(screen - 120, 320)
    }

    var body: some View {
        VStack(spacing: 0) {
            Header(store: store)
            ScrollView(.vertical) {
                Group {
                    switch store.page {
                    case .main:
                        MainPage(store: store)
                            .transition(.asymmetric(insertion: .move(edge: .leading).combined(with: .opacity),
                                                    removal: .move(edge: .leading).combined(with: .opacity)))
                    case .settings:
                        SettingsPage(store: store)
                            .transition(.asymmetric(insertion: .move(edge: .trailing).combined(with: .opacity),
                                                    removal: .move(edge: .trailing).combined(with: .opacity)))
                    }
                }
                .padding(.horizontal, 10)
                .padding(.bottom, 10)
                .background(GeometryReader { Color.clear.preference(key: HeightKey.self, value: $0.size.height) })
            }
            .scrollIndicators(contentHeight > maxHeight ? .automatic : .never)
            .frame(height: min(contentHeight, maxHeight))
            .onPreferenceChange(HeightKey.self) { contentHeight = $0 }
            Footer(store: store)
        }
        .frame(width: panelWidth)
    }
}

// MARK: - 머리줄 · 바닥줄

struct Header: View {
    @ObservedObject var store: PanelStore

    var body: some View {
        HStack(alignment: .center, spacing: 2) {
            if store.page == .settings {
                IconButton(symbol: "chevron.left", help: "돌아가기") {
                    withAnimation(.smooth(duration: 0.3)) { store.page = .main }
                }
                .keyboardShortcut(.escape, modifiers: [])
                Text("설정").font(.system(size: 14, weight: .semibold))
                Spacer()
            } else {
                Text("사용량").font(.system(size: 14, weight: .semibold))
                Spacer()
                IconButton(symbol: "arrow.clockwise", help: "지금 새로고침 (⌘R)",
                           spinning: store.payload.refreshing) {
                    if !store.payload.refreshing { store.send(.refresh) }
                }
                .keyboardShortcut("r", modifiers: .command)
                IconButton(symbol: "gearshape", help: "설정 (⌘,)") {
                    withAnimation(.smooth(duration: 0.3)) { store.page = .settings }
                }
                .keyboardShortcut(",", modifiers: .command)
            }
        }
        .padding(.leading, store.page == .settings ? 8 : 16)
        .padding(.trailing, 8)
        .padding(.top, 10)
        .padding(.bottom, 6)
    }
}

struct Footer: View {
    @ObservedObject var store: PanelStore

    var body: some View {
        VStack(spacing: 0) {
            Divider().opacity(0.4)
            HStack(spacing: 6) {
                Circle()
                    .fill(store.payload.refreshing ? Color.orange : Color.green)
                    .frame(width: 5, height: 5)
                Text(store.payload.refreshing ? "새로고침 중…" : store.payload.subtitle)
                    .font(.system(size: 10.5))
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .contentTransition(.opacity)
                Spacer()
                Button {
                    store.send(.quit)
                } label: {
                    Image(systemName: "power")
                        .font(.system(size: 11, weight: .semibold))
                        .frame(width: 22, height: 22)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .foregroundStyle(.secondary)
                .keyboardShortcut("q", modifiers: .command)
                .help("Usage Tracker 종료 (⌘Q)")
            }
            .padding(.leading, 16)
            .padding(.trailing, 10)
            .padding(.vertical, 6)
        }
    }
}

// MARK: - 본문

struct MainPage: View {
    @ObservedObject var store: PanelStore

    var body: some View {
        VStack(spacing: 6) {
            if let summary = store.payload.summary {
                SummaryBanner(summary: summary)
            }
            ForEach(store.payload.cards) { card in
                CardView(card: card, store: store)
            }
            ForEach(store.payload.notes) { note in
                NoteRow(note: note).padding(.horizontal, 8).padding(.top, 2)
            }
            if store.payload.cards.isEmpty && store.payload.notes.isEmpty {
                VStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("조회 중…").font(.system(size: 11.5)).foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, minHeight: 90)
            }
        }
    }
}

struct SummaryBanner: View {
    let summary: Summary

    private var calm: Bool { summary.level == .green || summary.level == .none }

    var body: some View {
        HStack(alignment: .center, spacing: 9) {
            Image(systemName: summary.level.symbol)
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(summary.level.color)
                .symbolRenderingMode(.hierarchical)
            VStack(alignment: .leading, spacing: 1) {
                Text(summary.text)
                    .font(.system(size: 12, weight: .semibold))
                    .fixedSize(horizontal: false, vertical: true)
                if let detail = summary.detail, !detail.isEmpty {
                    Text(detail)
                        .font(.system(size: 10.5))
                        .foregroundStyle(.secondary)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(calm ? Color.primary.opacity(0.045) : summary.level.color.opacity(0.14))
        )
        .accessibilityElement(children: .combine)
    }
}

struct CardView: View {
    let card: Card
    @ObservedObject var store: PanelStore
    @State private var hovering = false

    private var expanded: Bool { store.expanded.contains(card.id) }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            header
            VStack(alignment: .leading, spacing: 9) {
                ForEach(card.groups) { group in
                    GroupView(group: group, dimmed: card.dimmed, expanded: expanded, store: store)
                }
            }
            let important = card.notes.filter { $0.important && !store.inSummary($0) }
            let extra = card.notes.filter { !$0.important }
            if !important.isEmpty || (expanded && !extra.isEmpty) {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(important) { NoteRow(note: $0) }
                    if expanded { ForEach(extra) { NoteRow(note: $0) } }
                }
            }
            if expanded {
                details.transition(.opacity.combined(with: .move(edge: .top)))
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 11)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(Color.primary.opacity(hovering || expanded ? 0.07 : 0.045))
        )
        .opacity(card.dimmed ? 0.75 : 1)
        .onHover { hovering = $0 }
        .animation(.easeOut(duration: 0.15), value: hovering)
        .accessibilityElement(children: .contain)
        .accessibilityLabel(card.name)
    }

    private var header: some View {
        Button {
            withAnimation(.spring(response: 0.35, dampingFraction: 0.85)) { store.toggleExpanded(card.id) }
        } label: {
            HStack(spacing: 9) {
                ServiceIcon(path: card.icon, fallback: card.name, size: 26)
                VStack(alignment: .leading, spacing: 1) {
                    HStack(spacing: 6) {
                        Text(card.name).font(.system(size: 13, weight: .semibold)).lineLimit(1)
                        if let plan = card.plan { Chip(text: plan) }
                    }
                    if let account = card.account {
                        Text(account)
                            .font(.system(size: 10.5))
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                }
                Spacer(minLength: 4)
                if let badge = card.badge, !badge.isEmpty {
                    Chip(text: badge, tint: badgeTint, strong: true)
                }
                Image(systemName: "chevron.down")
                    .font(.system(size: 9.5, weight: .bold))
                    .foregroundStyle(.tertiary)
                    .rotationEffect(.degrees(expanded ? 180 : 0))
                    .opacity(hovering || expanded ? 1 : 0.6)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help(expanded ? "접기" : "자세히 보기")
    }

    private var badgeTint: Color {
        switch card.status {
        case "failed": return .red
        case "error": return .orange
        default: return .secondary
        }
    }

    private var details: some View {
        VStack(alignment: .leading, spacing: 8) {
            Divider().opacity(0.5)
            ForEach(card.groups) { group in
                HStack {
                    Text(group.label.map { "\($0) 메뉴바에 표시" } ?? "메뉴바에 표시")
                        .font(.system(size: 11.5))
                        .foregroundStyle(.secondary)
                    Spacer()
                    Toggle("", isOn: Binding(
                        get: { group.menubarOn },
                        set: { _ in store.send(.toggleMenubar(group.id)) }
                    ))
                    .toggleStyle(.switch)
                    .controlSize(.mini)
                    .labelsHidden()
                    .disabled(!group.canToggle)
                    .help(group.canToggle ? "메뉴바 표시 켜기/끄기" : "메뉴바에 하나는 남아 있어야 해요")
                }
            }
        }
    }
}

struct GroupView: View {
    let group: UsageGroup
    let dimmed: Bool
    let expanded: Bool
    @ObservedObject var store: PanelStore

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let label = group.label {
                Text(label)
                    .font(.system(size: 10.5, weight: .semibold))
                    .foregroundStyle(.secondary)
            }
            if group.windows.isEmpty {
                ForEach(group.notes) { NoteRow(note: $0) }
            } else {
                HStack(alignment: .top, spacing: 14) {
                    ForEach(group.windows) { window in
                        WindowGauge(window: window, dimmed: dimmed, expanded: expanded,
                                    appearToken: store.appearToken)
                    }
                }
                ForEach(group.notes.filter { ($0.important || expanded) && !store.inSummary($0) }) { NoteRow(note: $0) }
            }
        }
    }
}

/// 한도 하나(두 칸 중 하나): 「5시간 … 62%」 / 막대 / 리셋까지 남은 시간.
struct WindowGauge: View {
    let window: Window
    let dimmed: Bool
    let expanded: Bool
    let appearToken: Int

    private var tint: Color { dimmed ? .secondary : window.level.barColor }

    private var valueColor: Color {
        if dimmed || !window.hasValue { return .secondary }
        switch window.level {
        case .red: return .red
        case .yellow: return .orange
        default: return .primary
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                Text(window.label)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(.secondary)
                Spacer(minLength: 2)
                Text(window.display)
                    .font(.system(size: 14, weight: .semibold, design: .rounded).monospacedDigit())
                    .foregroundStyle(valueColor)
                    .contentTransition(.numericText(value: window.percent ?? 0))
                    .lineLimit(1)
            }
            UsageBar(fraction: window.hasValue ? window.fraction : 0, color: tint, appearToken: appearToken)
            Text(expanded && !window.absolute.isEmpty ? "\(window.absolute) 리셋" : window.relative)
                .font(.system(size: 10.5).monospacedDigit())
                .foregroundStyle(.tertiary)
                .lineLimit(1)
                .contentTransition(.opacity)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .help(window.absolute.isEmpty ? window.relative : "\(window.relative) · \(window.absolute)")
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(window.label) \(window.display) 사용, \(window.relative)")
    }
}

// MARK: - 설정

struct SettingsPage: View {
    @ObservedObject var store: PanelStore

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            section("메뉴바에 표시") {
                ForEach(store.payload.settings.menubar) { choice in
                    HStack {
                        Text(choice.name).font(.system(size: 12.5))
                        if choice.unavailable {
                            Text("설치 안 됨").font(.system(size: 10.5)).foregroundStyle(.tertiary)
                        }
                        Spacer()
                        Toggle("", isOn: Binding(
                            get: { choice.on },
                            set: { _ in store.send(.toggleMenubar(choice.service)) }
                        ))
                        .toggleStyle(.switch)
                        .controlSize(.mini)
                        .labelsHidden()
                        .disabled(!choice.canToggle)
                    }
                }
            }
            section("알림") {
                HStack {
                    Text("알림이 잘 오는지 확인").font(.system(size: 12.5))
                    Spacer()
                    PillButton(title: "테스트 알림", help: "테스트 알림 보내기") { store.send(.testNotification) }
                }
            }
            section("정보") {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(Array(store.payload.settings.info.enumerated()), id: \.offset) { _, line in
                        Text(line)
                            .font(.system(size: 11))
                            .foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Text("메뉴바 아이콘을 우클릭하면 기본 메뉴가 열려요")
                        .font(.system(size: 11))
                        .foregroundStyle(.secondary)
                }
            }
        }
        .padding(.top, 2)
    }

    private func section<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(.secondary)
                .textCase(nil)
            VStack(alignment: .leading, spacing: 8) { content() }
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .fill(Color.primary.opacity(0.045))
                )
        }
    }
}
