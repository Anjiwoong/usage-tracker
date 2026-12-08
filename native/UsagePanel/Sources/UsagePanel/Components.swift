import AppKit
import SwiftUI

extension Level {
    var color: Color {
        switch self {
        case .red: return .red
        case .yellow: return .orange
        case .green: return .green
        case .none: return .secondary
        }
    }

    /// 막대 색. 여유 있을 때는 강조색 하나로 차분하게, 경고·위험일 때만 색을 바꾼다.
    var barColor: Color {
        switch self {
        case .red: return .red
        case .yellow: return .orange
        case .green, .none: return .accentColor
        }
    }

    var symbol: String {
        switch self {
        case .red: return "xmark.octagon.fill"
        case .yellow: return "exclamationmark.triangle.fill"
        case .green, .none: return "checkmark.circle.fill"
        }
    }
}

/// 마우스를 올리면 둥근 배경이 깔리는 아이콘 버튼.
struct IconButton: View {
    let symbol: String
    let help: String
    var spinning = false
    let action: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            icon
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(hovering ? .primary : .secondary)
                .frame(width: 28, height: 28)
                .background(
                    RoundedRectangle(cornerRadius: 7, style: .continuous)
                        .fill(.primary.opacity(hovering ? 0.10 : 0))
                )
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help(help)
        .accessibilityLabel(help)
        .onHover { hovering = $0 }
        .animation(.easeOut(duration: 0.15), value: hovering)
    }

    @ViewBuilder private var icon: some View {
        if #available(macOS 15.0, *) {
            Image(systemName: symbol).symbolEffect(.rotate, options: .repeating, isActive: spinning)
        } else if spinning {
            ProgressView().controlSize(.small)
        } else {
            Image(systemName: symbol)
        }
    }
}

/// 강조색 알약 버튼(계정 [전환] 등).
struct PillButton: View {
    let title: String
    let help: String
    let action: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(Color.accentColor)
                .padding(.horizontal, 10)
                .padding(.vertical, 3)
                .background(Capsule().fill(Color.accentColor.opacity(hovering ? 0.22 : 0.12)))
                .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .help(help)
        .onHover { hovering = $0 }
        .animation(.easeOut(duration: 0.15), value: hovering)
    }
}

/// 요금제·상태 표시용 작은 알약.
struct Chip: View {
    let text: String
    var tint: Color = .secondary
    var strong = false

    var body: some View {
        Text(text)
            .font(.system(size: 10, weight: .semibold))
            .foregroundStyle(strong ? tint : Color.primary.opacity(0.75))
            .padding(.horizontal, 7)
            .padding(.vertical, 2)
            .background(Capsule().fill(tint.opacity(strong ? 0.16 : 0.12)))
            .fixedSize()
    }
}

/// 사용률 막대. 패널을 열 때(appearToken이 바뀔 때) 0에서 차오른다.
struct UsageBar: View {
    let fraction: Double
    let color: Color
    let appearToken: Int
    var height: CGFloat = 6
    @State private var shown: Double = 0

    var body: some View {
        GeometryReader { geometry in
            let width = geometry.size.width
            ZStack(alignment: .leading) {
                Capsule().fill(Color.primary.opacity(0.08))
                if shown > 0 {
                    Capsule()
                        .fill(color.gradient)
                        .frame(width: max(width * shown, height))
                }
            }
        }
        .frame(height: height)
        .onAppear { fill(from: 0) }
        .onChange(of: appearToken) { fill(from: 0) }
        .onChange(of: fraction) { fill(from: nil) }
        .accessibilityHidden(true)
    }

    private func fill(from start: Double?) {
        if let start {
            var transaction = Transaction()
            transaction.disablesAnimations = true
            withTransaction(transaction) { shown = start }
        }
        withAnimation(.spring(response: 0.7, dampingFraction: 0.86).delay(start == nil ? 0 : 0.06)) {
            shown = fraction
        }
    }
}

struct NoteRow: View {
    let note: Note

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            Image(systemName: symbol)
                .font(.system(size: 10.5, weight: .semibold))
                .foregroundStyle(tint)
            Text(note.text)
                .font(.system(size: 11.5, weight: note.kind == "alert" ? .semibold : .regular))
                .foregroundStyle(note.kind == "alert" ? tint : (note.kind == "error" ? Color.primary : Color.secondary))
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private var tint: Color {
        switch note.kind {
        case "alert": return (note.level ?? .yellow).color
        case "error": return .red
        default: return .secondary
        }
    }

    private var symbol: String {
        switch note.kind {
        case "alert": return note.level == .red ? "xmark.octagon.fill" : "exclamationmark.triangle.fill"
        case "error": return "exclamationmark.circle.fill"
        default: return "clock"
        }
    }
}

struct ServiceIcon: View {
    let path: String?
    let fallback: String
    var size: CGFloat = 22

    var body: some View {
        if let path, let image = NSImage(contentsOfFile: path) {
            Image(nsImage: image)
                .resizable()
                .interpolation(.high)
                .frame(width: size, height: size)
        } else {
            RoundedRectangle(cornerRadius: size * 0.25, style: .continuous)
                .fill(Color.secondary.opacity(0.2))
                .frame(width: size, height: size)
                .overlay(Text(String(fallback.prefix(1))).font(.system(size: size * 0.5, weight: .bold)))
        }
    }
}

/// 내용 높이를 재서 ScrollView 높이를 맞춘다(너무 길면 화면 안에서 스크롤).
struct HeightKey: PreferenceKey {
    static var defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) { value = max(value, nextValue()) }
}
