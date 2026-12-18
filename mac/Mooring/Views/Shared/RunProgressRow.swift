import SwiftUI
import WMKit

/// The last run started from one row, shown in that row: while it runs the newest output line,
/// the time it has run and Stop; once it ended the result and Show Output.
struct RunProgressRow: View {
    let key: RunKey
    @Environment(ActionRunner.self) private var runner
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var showsOutput = false

    var body: some View {
        if let progress = runner.progress(for: key) {
            VStack(alignment: .leading, spacing: 8) {
                if progress.isRunning {
                    running(progress)
                } else {
                    ended(progress)
                    if showsOutput {
                        ToolOutputDisclosure(lines: progress.transcript)
                    }
                }
            }
            .onChange(of: progress.startedAt) { showsOutput = false }
        }
    }

    private func running(_ progress: RunProgress) -> some View {
        HStack(spacing: 8) {
            ProgressView()
                .controlSize(.small)
            // An output line in the terminal's font; before the first one, what runs.
            Text(progress.runningLine)
                .font(progress.lastLine == nil ? .callout : .callout.monospaced())
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .truncationMode(.tail)
                .help(progress.runningLine)
            Spacer(minLength: 12)
            TimelineView(.periodic(from: progress.startedAt, by: 1)) { context in
                let elapsed = progress.elapsed(now: context.date)
                Text(elapsed.formatted(.time(pattern: .minuteSecond)))
                    .font(.callout.monospacedDigit())
                    .foregroundStyle(.secondary)
                    .accessibilityLabel(
                        "Running for " + elapsed.formatted(.units(allowed: [.hours, .minutes, .seconds], width: .wide))
                    )
            }
            if runner.running == key, runner.canStop {
                Button("Stop") { runner.stop() }
                    .help("Stop: " + progress.title)
            }
        }
        // Entering the group names the run, so Stop inside it reads as stopping that run.
        .accessibilityElement(children: .contain)
        .accessibilityLabel(progress.title)
    }

    private func ended(_ progress: RunProgress) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Label {
                Text(progress.resultLine ?? "")
                    .textSelection(.enabled)
                    .lineLimit(3)
                    .fixedSize(horizontal: false, vertical: true)
            } icon: {
                icon(progress)
            }
            Spacer(minLength: 12)
            // A refusal ran nothing, so it has no output to show.
            if progress.end != .refused {
                Button(showsOutput ? "Hide Output" : "Show Output") {
                    withAnimation(reduceMotion ? nil : .default) { showsOutput.toggle() }
                }
            }
        }
    }

    /// A run that went through with a step left unknown is neutral, not a green pass.
    @ViewBuilder
    private func icon(_ progress: RunProgress) -> some View {
        switch progress.end {
        case .done? where progress.result?.isUncertain == true:
            Image(systemName: "questionmark.circle.fill")
                .foregroundStyle(.secondary)
        case .done?:
            Image(systemName: "checkmark.circle.fill")
                .foregroundStyle(.green)
        case .failed?:
            Image(systemName: "xmark.circle.fill")
                .foregroundStyle(.red)
        case .stopped?:
            Image(systemName: "stop.circle.fill")
                .foregroundStyle(.secondary)
        case .refused?, nil:
            Image(systemName: "exclamationmark.circle.fill")
                .foregroundStyle(.secondary)
        }
    }
}
