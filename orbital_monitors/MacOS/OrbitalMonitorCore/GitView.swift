import Foundation

/// The views of `GET /m1/git/<agent>`: the summary, one area, or one file.
public enum GitViewKind: String, Codable, CaseIterable, Sendable {
  case summary
  case staged
  case unstaged
  case untracked
  case file
}

/// The located worktree's state; each case other than `ok` is shown as itself. A value a later host
/// adds is read as `OpenValue.unknown`.
public enum GitState: String, Codable, CaseIterable, Sendable {
  case ok
  case noFirstCommit = "no_first_commit"
  case notARepository = "not_a_repository"
  case worktreeUnavailable = "worktree_unavailable"
}

/// Where the worktree was found: the newest provider record (Claude's current directory from the
/// launcher's records, a Codex thread's `cwd`), or the configured workdir, used only while no
/// provider record exists and labelled as such. A value a later host adds is read as
/// `OpenValue.unknown`.
public enum LocationSource: String, Codable, CaseIterable, Sendable {
  case providerRecord = "provider_record"
  case configuredWorkdir = "configured_workdir"
}

/// An entry's change, from `--name-status -M` (a type change shows as `modified`). A value a later
/// host adds is read as `OpenValue.unknown`.
public enum GitChange: String, Codable, CaseIterable, Sendable {
  case added
  case modified
  case deleted
  case renamed
}

/// Where a change is: staged against HEAD, unstaged against the index, or untracked. A value a
/// later host adds is read as `OpenValue.unknown`.
public enum GitArea: String, Codable, CaseIterable, Sendable {
  case staged
  case unstaged
  case untracked
}

/// The located worktree. `worktree` is the directory inspected; the repository's paths (top level,
/// git directory, common directory, index) and the linked-worktree label are given together, and
/// are all `nil` exactly when that directory is not a repository.
public struct GitLocation: Codable, Hashable, Sendable {
  public let worktree: String
  @Nullable public var gitDir: String?
  @Nullable public var commonDir: String?
  @Nullable public var indexPath: String?
  @Nullable public var topLevel: String?
  @Nullable public var linkedWorktree: Bool?
  public let source: OpenValue<LocationSource>

  enum CodingKeys: String, CodingKey {
    case worktree
    case gitDir = "git_dir"
    case commonDir = "common_dir"
    case indexPath = "index_path"
    case topLevel = "top_level"
    case linkedWorktree = "linked_worktree"
    case source
  }
}

/// HEAD: a branch (unborn before the first commit), or a detached commit's full id.
public struct GitHead: Codable, Hashable, Sendable {
  @Nullable public var branch: String?
  @Nullable public var detachedCommit: String?

  enum CodingKeys: String, CodingKey {
    case branch
    case detachedCommit = "detached_commit"
  }
}

/// One changed path in one area.
public struct GitEntry: Codable, Hashable, Sendable {
  public let path: String
  @Nullable public var origPath: String?
  public let change: OpenValue<GitChange>
  public let area: OpenValue<GitArea>
  public let conflict: Bool
  public let binary: Bool
  public let oversized: Bool
  @Nullable public var addedLines: Int?
  @Nullable public var deletedLines: Int?

  enum CodingKeys: String, CodingKey {
    case path
    case origPath = "orig_path"
    case change
    case area
    case conflict
    case binary
    case oversized
    case addedLines = "added_lines"
    case deletedLines = "deleted_lines"
  }
}

/// The start of an untracked file confined to the worktree's root; `truncated` when the file goes
/// on.
public struct GitPreview: Codable, Hashable, Sendable {
  public let data: Data
  public let truncated: Bool
}

/// A file's patch (read-only `diff`, `--no-ext-diff --no-textconv`), cut at `cap_bytes`;
/// `truncated` when it was cut.
public struct GitPatch: Codable, Hashable, Sendable {
  public let data: Data
  public let truncated: Bool
  public let capBytes: Int

  enum CodingKeys: String, CodingKey {
    case data
    case truncated
    case capBytes = "cap_bytes"
  }
}

/// The reply of `GET /m1/git/<agent>` and, with `view` `summary`, the snapshot's Git summaries.
public struct GitView: Codable, Hashable, Sendable {
  public let agent: Agent
  public let view: GitViewKind
  @Nullable public var path: String?
  public let state: OpenValue<GitState>
  @Nullable public var location: GitLocation?
  @Nullable public var head: GitHead?
  public let entries: [GitEntry]
  @Nullable public var preview: GitPreview?
  @Nullable public var patch: GitPatch?
  public let refreshedAt: Date

  enum CodingKeys: String, CodingKey {
    case agent
    case view
    case path
    case state
    case location
    case head
    case entries
    case preview
    case patch
    case refreshedAt = "refreshed_at"
  }
}
