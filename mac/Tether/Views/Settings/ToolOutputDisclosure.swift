import SwiftUI

/// A run's output under its row: monospaced and selectable, as tall as its lines up to a limit,
/// then scrolling; it follows new lines until the owner scrolls up.
struct ToolOutputDisclosure: View {
    let lines: [String]
    @State private var followsEnd = true
    @State private var contentHeight: CGFloat = 0

    private static let maxHeight: CGFloat = 220
    private static let endID = "end"

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    Text(lines.joined(separator: "\n"))
                        .font(.callout.monospaced())
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(8)
                    Color.clear
                        .frame(height: 1)
                        .id(Self.endID)
                }
            }
            .onScrollGeometryChange(for: CGFloat.self) { geometry in
                geometry.contentSize.height
            } action: { _, height in
                contentHeight = height
            }
            .onScrollGeometryChange(for: Bool.self) { geometry in
                geometry.contentOffset.y + geometry.containerSize.height >= geometry.contentSize.height - 24
            } action: { _, atEnd in
                followsEnd = atEnd
            }
            .onChange(of: lines) {
                if followsEnd {
                    proxy.scrollTo(Self.endID, anchor: .bottom)
                }
            }
            .onAppear { proxy.scrollTo(Self.endID, anchor: .bottom) }
            .frame(height: min(max(contentHeight, 1), Self.maxHeight))
            .background(Color(nsColor: .textBackgroundColor), in: .rect(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.separator))
        }
    }
}
