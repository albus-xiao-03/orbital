import SwiftUI

/// The host and links panel: where the app stands with the host, the monitor key it reads, and
/// the host's hello: its machine, service, versions and sandboxes.
///
/// A shell: the health of the host's components and links, and its resource samples, are not
/// built yet.
struct HostStatusView: View {
  @Environment(AppModel.self) private var model

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      PanelTitle(title: "Host and links")
      Divider()
      ScrollView {
        VStack(alignment: .leading, spacing: 8) {
          Text(model.connectionText)
          if let stoppedText = model.stoppedText {
            Text(stoppedText)
              .foregroundStyle(.orange)
          }
          if let lastAnswerAt = model.lastAnswerAt {
            Text("Last verified answer: \(model.times.instant(lastAnswerAt))")
              .foregroundStyle(.secondary)
          }
          LabeledRows(rows: [LabeledValue("Monitor key", model.keyPath)])
          if let keyProblem = model.keyProblem {
            Text("The key file was refused, and the key read before stays in use: \(keyProblem)")
              .foregroundStyle(.orange)
          }
          Text("Host")
            .font(.subheadline.weight(.semibold))
          LabeledRows(rows: model.hostRows)
          Text("Versions")
            .font(.subheadline.weight(.semibold))
          LabeledRows(rows: model.versionRows)
          if !model.sandboxRows.isEmpty {
            Text("Sandboxes")
              .font(.subheadline.weight(.semibold))
            LabeledRows(rows: model.sandboxRows)
          }
        }
        .font(.callout)
        .textSelection(.enabled)
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
      }
    }
    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    .accessibilityElement(children: .contain)
    .accessibilityLabel("Host and links")
  }
}

/// Labels and values in two aligned columns, each value's detail in its tooltip.
struct LabeledRows: View {
  let rows: [LabeledValue]

  var body: some View {
    Grid(alignment: .leadingFirstTextBaseline, horizontalSpacing: 12, verticalSpacing: 4) {
      ForEach(rows) { row in
        GridRow {
          Text(row.label)
            .foregroundStyle(.secondary)
          Text(row.value)
            .help(row.detail)
        }
      }
    }
  }
}
