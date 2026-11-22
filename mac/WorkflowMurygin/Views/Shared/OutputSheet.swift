import SwiftUI
import WMKit

/// The streamed output of the runner's action: the last lines, the time it has run, Stop for a
/// streamed command, then the result line and Done.
struct OutputSheet: View {
    let runner: ActionRunner
    /// The output follows new lines until the owner scrolls up.
    @State private var followsEnd = true

    private static let endID = "end"

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline) {
                Text(runner.shown?.title ?? "")
                    .font(.headline)
                Spacer()
                elapsed
                    .font(.callout.monospacedDigit())
                    .foregroundStyle(.secondary)
            }
            output
            footer
        }
        .padding(20)
        .frame(width: 520, height: SettingsLayout.outputSheetHeight)
        .interactiveDismissDisabled(runner.isBusy)
    }

    private var output: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    Text(runner.lines.joined(separator: "\n"))
                        .font(.callout.monospaced())
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(10)
                    Color.clear
                        .frame(height: 1)
                        .id(Self.endID)
                }
            }
            .onScrollGeometryChange(for: Bool.self) { geometry in
                geometry.contentOffset.y + geometry.containerSize.height >= geometry.contentSize.height - 24
            } action: { _, atEnd in
                followsEnd = atEnd
            }
            .onChange(of: runner.lines) {
                if followsEnd {
                    proxy.scrollTo(Self.endID, anchor: .bottom)
                }
            }
            .background(Color(nsColor: .textBackgroundColor), in: .rect(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.separator))
        }
    }

    @ViewBuilder
    private var footer: some View {
        HStack(alignment: .firstTextBaseline) {
            if let result = runner.result {
                Label {
                    Text(result.line)
                } icon: {
                    resultIcon(result)
                }
                .textSelection(.enabled)
                .lineLimit(3)
            } else if runner.isBusy {
                ProgressView()
                    .controlSize(.small)
                Text("Running")
                    .foregroundStyle(.secondary)
            }
            Spacer()
            if runner.canStop {
                Button("Stop") { runner.stop() }
            } else if !runner.isBusy {
                Button("Done") { runner.dismiss() }
                    .keyboardShortcut(.defaultAction)
            }
        }
    }

    /// A run that went through with a step left unknown is neutral, not a green pass.
    @ViewBuilder
    private func resultIcon(_ result: RunResult) -> some View {
        if result.isUncertain {
            Image(systemName: "questionmark.circle.fill")
                .foregroundStyle(.secondary)
        } else {
            Image(systemName: result.ok ? "checkmark.circle.fill" : "xmark.circle.fill")
                .foregroundStyle(result.ok ? .green : .red)
        }
    }

    @ViewBuilder
    private var elapsed: some View {
        if let start = runner.shown?.startedAt {
            if let end = runner.endedAt {
                Text(Ages.duration(from: start, to: end))
            } else {
                TimelineView(.periodic(from: start, by: 1)) { context in
                    Text(Ages.duration(from: start, to: context.date))
                }
            }
        }
    }
}
