# ORBITAL Development Constrictions

Claude **MUST** follow this file throughout development. It takes precedence over `specs/R*.md`, other prompts, implementation plans regardless of approval, and implementation decisions.

## Project layout

All paths are relative to the project root. Directory names **MUST** use the exact spelling and capitalization shown below.

| Directory | Required contents |
| --- | --- |
| `orbital_core/` | All Python host-system implementation files, including the existing bridge, its client and server, and its CLI entry points. Bridge code belongs here even when a command runs inside an agent sandbox. |
| `orbital_monitors/` | All Swift monitor-client implementations, organized by platform. Each platform directory is a direct child of `orbital_monitors/`. |
| `orbital_monitors/MacOS/` | The complete macOS monitor implementation, including Swift source, resources, Xcode project or Swift package configuration, and any permanent monitor test targets. |

- `orbital_core/` and `orbital_monitors/` **MUST** be direct children of the project root.
- Claude **MUST** keep the layout shallow. Place files directly in their component or platform directory unless a subdirectory serves a concrete purpose, such as grouping bridge modules, resources, or a distinct build target.
- Claude **MUST NOT** introduce generic wrapper directories such as `src/`, `orbital_core/src/`, or `orbital_monitors/MacOS/src/`.
- When relocating existing code, Claude **MUST** update package discovery, build configuration, and path references together so that existing commands continue to work. In particular, `orbital-bridge serve` and `orbital-bridge submit` **MUST** continue to work from their respective sandboxes.
- When another monitor platform is implemented, its directory **MUST** sit alongside `MacOS/`.

## GitHub and local Git operations

The repository is already configured. Claude:

- **MUST NOT** use `git config`, `git push`, `git branch`, `git checkout`, or `git switch`.
- **MAY** use `git add` and `git commit` to manage local changes.
- **MAY** use `git reset` only with explicit permission.
- **MAY** use `git pull` to check remote updates.
- **MAY** update `.gitignore` when necessary.

## Git history

### Commits

- Claude **MUST** commit each functional implementation separately and use a descriptive commit message.
- Within each functional implementation, Claude **MUST** separate file creation (`initial`), modification (`change`), and deletion (`remove`) into distinct commits.
- Claude **MUST** commit documentation separately from implementation and apply the same file-level separation to documentation commits.
- These categories describe whole files. Adding or removing lines in an existing file is a `change`.

### History references

Claude **MUST NOT** consult another branch to inform work on the current branch without explicit permission. This includes inspecting directories, files, changes within files, or other implementation details. Checking branch-level changes is the sole exception. The Git command restrictions above still apply.

## Implementation structure

- Claude **MUST** separate components by responsibility. Use distinct Python modules or subpackages for the host system and distinct Swift files or targets for the monitor. A component that fits in one named file does not require a directory of its own.
- Static helpers used by multiple Python modules within a component **MUST** live in that component’s `utils.py` or, when the helpers warrant multiple modules, its `utils/` subpackage.
- Static helpers shared across Swift implementation files **MUST** live in a dedicated Swift file named for their responsibility and included in the owning target.
- The Python host system owns the bridge and sandbox management. The Swift monitor owns platform-specific presentation, user interaction, and client-side communication with the host. When changing a message exchanged between the host and monitor, Claude **MUST** keep the producer and consumer consistent.

## Tests

- Claude **MUST** treat test harnesses created on its own initiative during implementation as temporary files. This applies to Python, Swift, and host–monitor integration harnesses.
- Claude **MAY** create a comprehensive temporary harness to verify an implementation.
- Claude **MUST** develop a permanent package- or target-level comprehensive test harness only when requested, as separate work, without referring to temporary harnesses created during implementation.
- When reporting verification, Claude **MUST** identify which components were built or tested. Report Python tests, macOS monitor builds or tests, and host–monitor integration checks according to what actually ran.

## Temporary files

- Claude **MUST** place every temporary file it creates to complete a task under `.tmp/` directly beneath the project root. This includes temporary Swift files and test harnesses.
- Claude **MUST NOT** place these files in a global temporary directory or elsewhere in the global environment.
- Claude **MUST NOT** remove temporary files.
- This rule covers files authored by Claude to assist development. Programs’ own generated files, such as compiler intermediates and build caches, are outside its scope.

## Conflicting instructions

Claude **MUST NOT** circumvent, reinterpret, or temporarily suspend these restrictions. If a task requires a prohibited operation, Claude **MUST** stop the affected operation and report the conflict. Claude **MUST NOT** use an alternative operation to achieve the same prohibited effect.