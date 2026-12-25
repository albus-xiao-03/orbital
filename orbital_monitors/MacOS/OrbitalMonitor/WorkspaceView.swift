import SwiftUI

/// The default workspace: the context header above; the Codex conversation, the primary panel,
/// beside the Codex and Claude terminals; and below them the bridge reports, Git, usage, and
/// host and links panels.
///
/// Every panel is present and labelled. Both terminals can be shown together, each in its own
/// resizable pane with its own focus, scrollback and size, or collapsed from the toolbar, and the
/// conversation stays usable with both collapsed. Collapsing a pane only stops reading its
/// terminal, and sends the host nothing of its own. A panel not built yet is a labelled
/// placeholder that says what the host reports for its part.
struct WorkspaceView: View {
  @Environment(AppModel.self) private var model
  @SceneStorage("workspace.showsCodexTerminal") private var showsCodexTerminal = true
  @SceneStorage("workspace.showsClaudeTerminal") private var showsClaudeTerminal = true

  var body: some View {
    VStack(spacing: 0) {
      ContextHeaderView()
      Divider()
      VSplitView {
        HSplitView {
          ConversationView()
            .frame(minWidth: 360, maxWidth: .infinity, maxHeight: .infinity)
            .layoutPriority(1)
          if showsCodexTerminal {
            TerminalPaneView(pane: model.codexPane)
              .frame(minWidth: 240, maxWidth: .infinity, maxHeight: .infinity)
          }
          if showsClaudeTerminal {
            TerminalPaneView(pane: model.claudePane)
              .frame(minWidth: 240, maxWidth: .infinity, maxHeight: .infinity)
          }
        }
        .frame(minHeight: 280, maxHeight: .infinity)
        HStack(spacing: 0) {
          BridgeReportsView()
          Divider()
          PlaceholderPanel(title: "Git: Claude | Codex", part: "git")
          Divider()
          PlaceholderPanel(title: "Usage: Claude | Codex", part: "usage")
          Divider()
          HostStatusView()
        }
        .frame(minHeight: 160, idealHeight: 220, maxHeight: .infinity)
      }
    }
    .frame(minWidth: 960, minHeight: 600)
    .toolbar {
      ToolbarItemGroup {
        Toggle(isOn: $showsCodexTerminal) {
          Label("Codex terminal", systemImage: "terminal")
        }
        .help("Show or hide the Codex terminal; hiding it only stops reading it")
        Toggle(isOn: $showsClaudeTerminal) {
          Label("Claude terminal", systemImage: "terminal.fill")
        }
        .help("Show or hide the Claude terminal; hiding it only stops reading it")
      }
    }
    .onAppear {
      model.start()
    }
  }
}

/// A labelled panel whose content is not built yet: its title, a note saying so, and what the
/// host's last snapshot said of its part, when it has one.
struct PlaceholderPanel: View {
  @Environment(AppModel.self) private var model
  let title: String
  let part: String?

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      PanelTitle(title: title)
      Divider()
      VStack(alignment: .leading, spacing: 6) {
        Text("Not built yet.")
        if let part {
          Text(model.partText(part))
            .foregroundStyle(.secondary)
        }
      }
      .font(.callout)
      .padding(10)
      Spacer(minLength: 0)
    }
    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    .accessibilityElement(children: .contain)
    .accessibilityLabel(title)
  }
}
