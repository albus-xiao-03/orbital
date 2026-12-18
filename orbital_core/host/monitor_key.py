"""The monitor key (plan R3 D15): the key the app signs its requests to the monitor with, and
the host its responses.

The host creates it at its first start and keeps it across restarts: 32 random bytes, as one
line of base64url text, in a file only its owner may read (mode ``0600``). The file is written
whole into an exclusive temporary beside it, synced, then linked into place, so a key that is
already there is never written over and a crash leaves no partial key. The host reads it back
as it reads a link key (:func:`read_secret_file`, :meth:`SharedKey.from_text`): a symbolic
link, a file that is not regular, another user's file, a file with any permission for its
group or others (modes ``0600`` and ``0400`` both read), or a text that is not one key line
refuses the start.

Rotation is the operator's: stop the host, remove the file and start the host again; the app
reads the file again when the host answers ``401``. The key never leaves the host's user: it is
not in any child's environment (SA-3), and the credential guard looks for its text (R2 section
6.7).
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import secrets
import sys
from dataclasses import dataclass, field
from pathlib import Path

from orbital_core.bridges.auth.shared_key import SharedKey
from orbital_core.bridges.utils import credential_texts, read_secret_file

KEY_FILE_VARIABLE = "ORBITAL_MONITOR_KEY_FILE"
"""Where the monitor key is, when not at its default place."""
KEY_BYTES = 32
"""The key's length in bytes (plan R3 D15)."""
KEY_FILE_NAME = "monitor.key"
MACOS_KEY_DIRECTORY = Path("~/Library/Application Support/ORBITAL")
"""The key's directory on macOS (plan R3 D15), where the app reads it."""
KEY_MODE = 0o600
DIRECTORY_MODE = 0o700


def default_key_path(state_dir: Path, *, platform: str | None = None) -> Path:
    """The monitor key's default place: D15's path on macOS, ``<state>/monitor.key``
    elsewhere. *platform* is ``sys.platform`` unless given."""
    if (platform or sys.platform) == "darwin":
        return MACOS_KEY_DIRECTORY.expanduser() / KEY_FILE_NAME
    return state_dir / KEY_FILE_NAME


@dataclass(frozen=True, slots=True)
class MonitorKeyFile:
    """The monitor key as the host read it: the key, the texts the credential guard looks for,
    the SHA-256 of its bytes (recorded in the store, so that a changed key is noticed at the
    next start), and whether this start created it. Neither the key nor its texts appear in
    ``repr``."""

    path: Path
    key: SharedKey
    texts: tuple[str, ...] = field(repr=False)
    sha256: str
    created: bool


def load_monitor_key(path: Path) -> MonitorKeyFile:
    """The monitor key at *path*, created first when no file is there.

    Raises ``ValueError`` when *path* is relative, when what is there is not a key file this
    user alone may read (``read_secret_file``'s rules), or when it is not base64url text of at
    least 32 bytes; ``OSError`` when the directory or the new key cannot be created, written or
    linked into place (a key another start linked first is kept and read)."""
    if not path.is_absolute():
        raise ValueError(f"the monitor key's path must be absolute, not {path}")
    created = _create(path)
    text = read_secret_file(path, "the monitor key")
    key = SharedKey.from_text(text)
    return MonitorKeyFile(
        path=path,
        key=key,
        texts=credential_texts(key.secret, text),
        sha256=hashlib.sha256(key.secret).hexdigest(),
        created=created,
    )


def _create(path: Path) -> bool:
    """Write a new key to *path* unless something is already there; whether it was written.

    The temporary is created exclusively, without following a link, synced, and linked into
    place: ``link`` fails when *path* exists (a file, or a link of any kind), and then the
    existing entry is read and judged as it is."""
    if os.path.lexists(path):
        return False
    directory = path.parent
    directory.mkdir(mode=DIRECTORY_MODE, parents=True, exist_ok=True)
    temporary = directory / f".{path.name}.{secrets.token_hex(8)}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    descriptor = os.open(temporary, flags, KEY_MODE)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(f"{secrets.token_urlsafe(KEY_BYTES)}\n".encode("ascii"))
            handle.flush()
            os.fchmod(handle.fileno(), KEY_MODE)
            os.fsync(handle.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            return False
        _sync_directory(directory)
        return True
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink()


def _sync_directory(directory: Path) -> None:
    """Make the new entry in *directory* durable (best effort where directories cannot be
    opened for syncing)."""
    try:
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:
        return
    try:
        with contextlib.suppress(OSError):
            os.fsync(descriptor)
    finally:
        os.close(descriptor)
