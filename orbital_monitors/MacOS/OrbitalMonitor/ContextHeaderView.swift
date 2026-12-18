import SwiftUI

/// The workspace's header: the host, engagement, workspace, Codex thread, Claude session and the
/// running task's deadline, so that no two hosts, sessions or workspaces can be confused.
///
/// Ids are cut to their first eight characters, with the whole id in each item's tooltip; every
/// value can be selected and copied. The deadline shows your time zone with UTC beside it.
struct ContextHeaderView: View {
  @Environment(AppModel.self) private var model

  var body: some View {
    HStack(alignment: .top, spacing: 20) {
      ForEach(model.contextItems) { item in
        VStack(alignment: .leading, spacing: 2) {
          Text(item.label)
            .font(.caption)
            .foregroundStyle(.secondary)
          Text(item.value)
            .font(.callout.monospaced())
            .lineLimit(1)
            .truncationMode(.middle)
            .textSelection(.enabled)
        }
        .help(item.detail)
        .accessibilityElement(children: .combine)
      }
      Spacer(minLength: 0)
    }
    .padding(.horizontal, 12)
    .padding(.vertical, 8)
  }
}

/// A panel's title bar: its name, and a detail beside it when there is one.
struct PanelTitle: View {
  let title: String
  var detail: String?

  var body: some View {
    HStack(spacing: 8) {
      Text(title)
        .font(.headline)
      if let detail {
        Text(detail)
          .font(.caption)
          .foregroundStyle(.secondary)
          .lineLimit(1)
          .truncationMode(.middle)
      }
      Spacer(minLength: 0)
    }
    .padding(.horizontal, 10)
    .padding(.vertical, 6)
  }
}
