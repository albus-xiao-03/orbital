import OrbitalMonitorCore
import SwiftUI

/// One terminal's pane (plan R3 6.1): the terminal in SwiftTerm, with its status and the host's
/// reason beside it (exit, detach and connectivity among them), who holds its input, where the
/// reading stands, and what became of your input.
///
/// The pane reads its terminal while it is shown: hiding or closing it only stops reading, and
/// sends the host nothing of its own (what you typed before is still sent). Your keys reach the
/// terminal only while the pane has the focus, drawn as its outline, and the host offers the
/// terminal input; otherwise the pane says why it is read-only.
struct TerminalPaneView: View {
  @Environment(AppModel.self) private var model

  /// The pane shown.
  let pane: TerminalPane

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      PanelTitle(title: pane.title, detail: pane.terminal?.label)
      Divider()
      VStack(alignment: .leading, spacing: 2) {
        Text(pane.statusText)
        if let writerText = pane.writerText {
          Text(writerText)
            .foregroundStyle(.secondary)
        }
        if let readOnlyText = pane.readOnlyText {
          Text(readOnlyText)
            .foregroundStyle(.orange)
        }
        Text(pane.readingText)
          .foregroundStyle(.secondary)
        ForEach(notes, id: \.self) { note in
          Text(note)
            .foregroundStyle(.secondary)
        }
        if let problemText = pane.problemText {
          Text(problemText)
            .foregroundStyle(.orange)
        }
      }
      .font(.caption)
      .lineLimit(2)
      .textSelection(.enabled)
      .padding(.horizontal, 8)
      .padding(.vertical, 4)
      .frame(maxWidth: .infinity, alignment: .leading)
      Divider()
      SwiftTermBridge(pane: pane, model: model)
        .overlay {
          if model.focusedAgent == pane.agent {
            Rectangle()
              .strokeBorder(Color.accentColor, lineWidth: 2)
              .allowsHitTesting(false)
          }
        }
    }
    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    .accessibilityElement(children: .contain)
    .accessibilityLabel(pane.title)
  }

  /// The pane's input, output and size, each in one sentence, those it has.
  private var notes: [String] {
    [pane.inputText, pane.outputText, pane.sizeText].compactMap { $0 }
  }
}
