import SwiftUI

/// The Codex conversation, the workspace's primary panel.
///
/// A shell: it names the engagement's Codex thread and says what the host's last snapshot said
/// of the conversation. The transcript, tool activity, requests and composer are not built yet.
struct ConversationView: View {
  @Environment(AppModel.self) private var model

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      PanelTitle(title: "Codex conversation", detail: model.codexThreadText)
      Divider()
      VStack(alignment: .leading, spacing: 6) {
        Text("The transcript and the composer are not built yet.")
        Text(model.partText("codex"))
          .foregroundStyle(.secondary)
      }
      .font(.callout)
      .padding(10)
      Spacer(minLength: 0)
    }
    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    .accessibilityElement(children: .contain)
    .accessibilityLabel("Codex conversation")
  }
}
