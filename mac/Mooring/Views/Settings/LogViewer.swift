import AppKit
import SwiftUI
import WMKit

/// The last lines of one log: source, level, search, Follow, and the file in Finder or Console.
/// It reads only; nothing is sent anywhere.
struct LogViewer: View {
    @Environment(LogStore.self) private var logs

    var body: some View {
        @Bindable var logs = logs
        Section("Logs") {
            Picker("Log", selection: $logs.source) {
                ForEach(logs.sources.filter(\.inStateFolder), id: \.self) { source in
                    Text(source.rawValue).tag(source)
                }
                Divider()
                ForEach(logs.sources.filter { !$0.inStateFolder }, id: \.self) { source in
                    Text(source.rawValue).tag(source)
                }
            }
            Picker("Level", selection: $logs.filter) {
                ForEach(LogFilter.allCases, id: \.self) { filter in
                    Text(Self.title(filter)).tag(filter)
                }
            }
            HStack(spacing: 12) {
                LogSearchField(text: $logs.search, prompt: "Search the log")
                Toggle("Follow", isOn: $logs.follow)
                    .toggleStyle(.checkbox)
                    .help("Show new lines as the log grows")
            }
            MonospacedText(text: text, highlightsLevels: true, followsEnd: logs.follow)
                .accessibilityLabel(logs.source.rawValue)
                .frame(height: 260)
                .overlay {
                    if let empty {
                        Text(empty)
                            .foregroundStyle(.secondary)
                    }
                }
                .clipShape(.rect(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.separator))
            HStack(spacing: 10) {
                Text(footnote)
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.middle)
                Spacer(minLength: 12)
                Button("Reveal in Finder") {
                    NSWorkspace.shared.activateFileViewerSelecting([logs.url])
                }
                .disabled(!logs.fileExists)
                Button("Open in Console") { openInConsole() }
                    .disabled(!logs.fileExists || Self.console == nil)
                Menu("Folders") {
                    folder(logs.stateFolder, title: "Open State Folder")
                    folder(logs.configFolder, title: "Open Config Folder")
                }
                .fixedSize()
            }
        }
    }

    private func folder(_ url: URL, title: String) -> some View {
        Button(title) { NSWorkspace.shared.open(url) }
            .disabled(!FileManager.default.fileExists(atPath: url.path))
            .help((url.path as NSString).abbreviatingWithTildeInPath)
    }

    private var text: String {
        logs.shown.map(\.text).joined(separator: "\n")
    }

    private var empty: String? {
        if !logs.fileExists {
            return "This log has not been written yet"
        }
        if logs.lines.isEmpty {
            return "The log is empty"
        }
        return logs.shown.isEmpty ? "No lines match" : nil
    }

    private var footnote: String {
        guard logs.fileExists else { return (logs.url.path as NSString).abbreviatingWithTildeInPath }
        let total = logs.lines.count
        let shown = logs.shown.count
        if shown != total {
            return "\(shown) of \(total) lines"
        }
        return total == 1 ? "1 line" : total >= 2000 ? "The last \(total) lines" : "\(total) lines"
    }

    private static func title(_ filter: LogFilter) -> String {
        switch filter {
        case .all: "All lines"
        case .info: "Info and above"
        case .warning: "Warnings and errors"
        case .error: "Errors only"
        }
    }

    private static let console = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.apple.Console")

    private func openInConsole() {
        guard let console = Self.console else { return }
        NSWorkspace.shared.open([logs.url], withApplicationAt: console, configuration: NSWorkspace.OpenConfiguration())
    }
}

/// Read-only monospaced text that can be selected and searched with Command-F; log level words
/// stand out when asked. It follows the end as text arrives when asked.
struct MonospacedText: NSViewRepresentable {
    let text: String
    var highlightsLevels = false
    var followsEnd = false

    final class Coordinator {
        var shown: String?
    }

    func makeCoordinator() -> Coordinator {
        Coordinator()
    }

    func makeNSView(context: Context) -> NSScrollView {
        let scrollView = NSTextView.scrollableTextView()
        scrollView.borderType = .noBorder
        scrollView.autohidesScrollers = true
        if let textView = scrollView.documentView as? NSTextView {
            textView.isEditable = false
            textView.isSelectable = true
            textView.isRichText = false
            textView.usesFindBar = true
            textView.isIncrementalSearchingEnabled = true
            textView.drawsBackground = true
            textView.backgroundColor = .textBackgroundColor
            textView.textContainerInset = NSSize(width: 4, height: 6)
        }
        return scrollView
    }

    func updateNSView(_ scrollView: NSScrollView, context: Context) {
        guard context.coordinator.shown != text, let textView = scrollView.documentView as? NSTextView else {
            return
        }
        context.coordinator.shown = text
        textView.textStorage?.setAttributedString(attributed())
        if followsEnd {
            textView.scrollToEndOfDocument(nil)
        }
    }

    private static let font = NSFont.monospacedSystemFont(ofSize: NSFont.smallSystemFontSize, weight: .regular)
    private static let boldFont = NSFont.monospacedSystemFont(ofSize: NSFont.smallSystemFontSize, weight: .semibold)
    private static let levelWords = try? NSRegularExpression(
        pattern: #"^\S+ \S+ (ERROR|CRITICAL|WARNING)\b"#, options: [.anchorsMatchLines]
    )

    /// Orange is too light for text on a light background; a darker shade keeps it legible.
    private static let warning = NSColor(name: nil) { appearance in
        appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
            ? .systemOrange
            : NSColor.systemOrange.blended(withFraction: 0.3, of: .black) ?? .systemOrange
    }

    /// A wrapped line goes on indented, so each log line starts at the margin.
    private static let paragraph: NSParagraphStyle = {
        let style = NSMutableParagraphStyle()
        style.headIndent = ("    " as NSString).size(withAttributes: [.font: font]).width
        return style
    }()

    private func attributed() -> NSAttributedString {
        let result = NSMutableAttributedString(
            string: text,
            attributes: [.font: Self.font, .foregroundColor: NSColor.labelColor, .paragraphStyle: Self.paragraph]
        )
        guard highlightsLevels, let levelWords = Self.levelWords else { return result }
        let whole = NSRange(location: 0, length: (text as NSString).length)
        for match in levelWords.matches(in: text, range: whole) {
            let word = match.range(at: 1)
            let color = (text as NSString).substring(with: word) == "WARNING" ? Self.warning : NSColor.systemRed
            result.addAttributes([.font: Self.boldFont, .foregroundColor: color], range: word)
        }
        return result
    }
}

/// The system search field, with its magnifier and clear button; it filters as one types.
struct LogSearchField: NSViewRepresentable {
    @Binding var text: String
    let prompt: String

    func makeCoordinator() -> Coordinator {
        Coordinator(text: $text)
    }

    func makeNSView(context: Context) -> NSSearchField {
        let field = UnfocusedSearchField()
        field.placeholderString = prompt
        field.sendsSearchStringImmediately = true
        field.delegate = context.coordinator
        field.setContentHuggingPriority(.defaultLow, for: .horizontal)
        return field
    }

    func updateNSView(_ field: NSSearchField, context: Context) {
        if field.stringValue != text {
            field.stringValue = text
        }
    }

    /// The pane opens with no field focused: searching is something the owner starts.
    final class UnfocusedSearchField: NSSearchField {
        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            DispatchQueue.main.async { [weak self] in
                guard let self, let editor = self.currentEditor(), self.window?.firstResponder === editor else {
                    return
                }
                self.window?.makeFirstResponder(nil)
            }
        }
    }

    final class Coordinator: NSObject, NSSearchFieldDelegate {
        @Binding var text: String

        init(text: Binding<String>) {
            _text = text
        }

        func controlTextDidChange(_ notification: Notification) {
            guard let field = notification.object as? NSSearchField else { return }
            text = field.stringValue
        }
    }
}
