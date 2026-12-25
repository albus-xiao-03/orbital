import OrbitalMonitorCore
import SwiftUI

/// The bridge reports: R2's task events as the host's events channel brings them, oldest first,
/// each with its time, its kind and who published it, its task cut short and its payload; the
/// ids and the payload in full in its tooltip. A mark stands where a reload of the host's state
/// may have skipped events. The newest row is kept in view as rows arrive.
struct BridgeReportsView: View {
  @Environment(AppModel.self) private var model

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      PanelTitle(title: "Bridge reports", detail: model.reportsCountText)
      Divider()
      if model.stoppedChannels.contains(.events) {
        Text("The host does not serve the events channel.")
          .font(.callout)
          .foregroundStyle(.orange)
          .padding(10)
      }
      if model.reports.isEmpty {
        Text("No task events since the app began following the host.")
          .font(.callout)
          .foregroundStyle(.secondary)
          .padding(10)
        Spacer(minLength: 0)
      } else {
        ScrollViewReader { proxy in
          List(model.reportLines) { line in
            ReportRow(line: line)
          }
          .onChange(of: model.reports.last?.id) { _, last in
            if let last {
              proxy.scrollTo(last, anchor: .bottom)
            }
          }
        }
      }
    }
    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    .accessibilityElement(children: .contain)
    .accessibilityLabel("Bridge reports")
  }
}

/// One row of the bridge reports: an event, or a mark where events may be missing.
private struct ReportRow: View {
  let line: ReportLine

  var body: some View {
    if line.isMark {
      Text("\(line.kind): \(line.detail).")
        .font(.caption)
        .foregroundStyle(.orange)
        .help(line.full)
    } else {
      VStack(alignment: .leading, spacing: 2) {
        HStack(spacing: 8) {
          Text(line.time)
            .foregroundStyle(.secondary)
          Text(line.kind)
            .fontWeight(.semibold)
          Text("task \(line.task)")
            .foregroundStyle(.secondary)
        }
        Text(line.detail)
          .font(.caption.monospaced())
          .lineLimit(2)
          .truncationMode(.tail)
      }
      .font(.caption)
      .help(line.full)
    }
  }
}
