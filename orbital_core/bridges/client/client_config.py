"""Settings of the bridge client: R1's ChatGPT-side commands and the Codex-side commands.

R1's commands (``submit``, ``wait``, ``ping``) read the key from ``ORBITAL_BRIDGE_KEY``. The
Codex-side commands (``delegate``, ``task``, ``selection``; plan R1a section 7.8) read the
coordinator credential from ``ORBITAL_BRIDGE_CREDENTIAL_PATH`` (default
``~/.config/orbital/coordinator.credential``) and send ``ORBITAL_CODEX_THREAD_ID`` as the thread
hint, which never authenticates (D9). Both use ``ORBITAL_BRIDGE_URL`` and the same timeout,
retry and size settings.

Beside the key, the settings keep its text as it was read (plan R2 section 6.7): the
Codex-side commands refuse to send a brief, a purpose or a reply that contains it.
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Self
from urllib.parse import urlsplit

from orbital_core.bridges.auth.shared_key import SharedKey
from orbital_core.bridges.models.utils import is_uuid
from orbital_core.bridges.utils import credential_texts, env_float, env_int, env_text

KEY_VARIABLE = "ORBITAL_BRIDGE_KEY"
CREDENTIAL_VARIABLE = "ORBITAL_BRIDGE_CREDENTIAL_PATH"
THREAD_VARIABLE = "ORBITAL_CODEX_THREAD_ID"
DEFAULT_CREDENTIAL_PATH = "~/.config/orbital/coordinator.credential"
MAX_CREDENTIAL_BYTES = 4096


@dataclass(frozen=True, slots=True)
class ClientConfig:
    """Settings of the bridge client (plan section 13).

    ``url`` must be ``http://host[:port]`` with no path, query, fragment or userinfo.
    ``execution_timeout_seconds`` is sent with each task and enforced by the server;
    ``max_wait_seconds`` is the client's own waiting budget and is never sent (``None`` means
    the execution timeout plus :attr:`WAIT_GRACE_SECONDS`). ``thread_hint`` is the Codex
    thread a v2 request names (a canonical UUID, or ``None``); ``key_source`` names where the
    key came from, for messages, and ``key_text`` is the key's text as it was read (``""``:
    not known), which never appears in ``repr`` (plan R2 section 6.7).
    """

    key: SharedKey
    url: str = "http://host.docker.internal:8765"
    execution_timeout_seconds: int = 1800
    max_wait_seconds: float | None = None
    poll_interval_seconds: float = 2.0
    request_timeout_seconds: float = 30.0
    max_retries: int = 5
    max_request_bytes: int = 1048576
    use_env_proxy: bool = True
    thread_hint: str | None = None
    key_source: str = KEY_VARIABLE
    key_text: str = field(default="", repr=False, compare=False)

    WAIT_GRACE_SECONDS: ClassVar[float] = 60.0

    def __post_init__(self) -> None:
        if not isinstance(self.key, SharedKey):
            raise ValueError("key must be a SharedKey")
        if not isinstance(self.url, str):
            raise ValueError("url must be a string")
        parts = urlsplit(self.url.strip())
        try:
            parts.port  # noqa: B018 - raises ValueError for an invalid port
        except ValueError:
            raise ValueError(f"the bridge URL {self.url!r} has an invalid port") from None
        if (
            parts.scheme != "http"
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.path not in ("", "/")
            or parts.query
            or parts.fragment
        ):
            raise ValueError(
                f"the bridge URL must be http://host[:port] with no path, query or credentials, "
                f"not {self.url!r}"
            )
        object.__setattr__(self, "url", f"http://{parts.netloc}")
        for name in ("execution_timeout_seconds", "max_request_bytes"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be an integer of at least 1")
        if (
            isinstance(self.max_retries, bool)
            or not isinstance(self.max_retries, int)
            or self.max_retries < 0
        ):
            raise ValueError("max_retries must be an integer of at least 0")
        for name, minimum, optional in (
            ("poll_interval_seconds", 0.0, False),
            ("request_timeout_seconds", 0.0, False),
            ("max_wait_seconds", 0.0, True),
        ):
            value = getattr(self, name)
            if optional and value is None:
                continue
            finite = (
                isinstance(value, int | float)
                and not isinstance(value, bool)
                and math.isfinite(value)
            )
            # Timeouts and intervals must be positive; a zero wait budget means a single poll.
            if not finite or not (value >= minimum if optional else value > minimum):
                kind = "a non-negative number or None" if optional else "a positive number"
                raise ValueError(f"{name} must be {kind}")
        if not isinstance(self.use_env_proxy, bool):
            raise ValueError("use_env_proxy must be a bool")
        if self.thread_hint is not None and not is_uuid(self.thread_hint):
            raise ValueError(f"the thread hint {self.thread_hint!r} is not a canonical UUID")
        if not isinstance(self.key_text, str):
            raise ValueError("key_text must be a string")
        try:
            credential_texts(self.key.secret, self.key_text)
        except ValueError:
            raise ValueError("key_text must be the key's text") from None

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Self:
        """Build the settings from ``ORBITAL_BRIDGE_*`` variables; unset ones keep the defaults."""
        source = os.environ if env is None else env
        key_text = source.get(KEY_VARIABLE, "").strip()
        if not key_text:
            raise ValueError(f"{KEY_VARIABLE} is not set; use the same key as the server")
        try:
            key = SharedKey.from_text(key_text)
        except ValueError as exc:
            raise ValueError(f"{KEY_VARIABLE} is invalid: {exc}") from None
        return cls(key=key, key_text=key_text, **_settings(source))

    @classmethod
    def from_session_env(cls, env: Mapping[str, str] | None = None) -> Self:
        """The Codex-side commands' settings: the coordinator credential from its file, the
        thread hint, and the shared ``ORBITAL_BRIDGE_*`` settings."""
        source = os.environ if env is None else env
        path = credential_path(source)
        try:
            with path.open("rb") as handle:
                raw = handle.read(MAX_CREDENTIAL_BYTES + 1)
        except OSError as exc:
            raise ValueError(
                f"the coordinator credential {path} cannot be read ({exc.strerror}); set "
                f"{CREDENTIAL_VARIABLE} to the file orbital-control engagement create wrote"
            ) from None
        if len(raw) > MAX_CREDENTIAL_BYTES:
            raise ValueError(f"the coordinator credential {path} is not a credential file")
        try:
            text = raw.decode("ascii").strip()
            key = SharedKey.from_text(text)
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError(f"the coordinator credential in {path} is invalid: {exc}") from None
        thread = source.get(THREAD_VARIABLE, "").strip() or None
        if thread is not None and not is_uuid(thread):
            raise ValueError(f"{THREAD_VARIABLE} is not a canonical UUID")
        return cls(
            key=key,
            key_text=text,
            thread_hint=thread,
            key_source=f"the coordinator credential ({path})",
            **_settings(source),
        )

    @property
    def key_texts(self) -> tuple[str, ...]:
        """The texts of the key this client holds, which the Codex-side commands refuse to
        send in a brief, a purpose or a reply (plan R2 section 6.7): as it was read, and its
        bytes' own base64url form."""
        return credential_texts(self.key.secret, self.key_text)

    def wait_budget(self, execution_timeout_seconds: int | None = None) -> float:
        """The default waiting budget: ``max_wait_seconds``, or the execution timeout plus 60 s."""
        if self.max_wait_seconds is not None:
            return float(self.max_wait_seconds)
        timeout = (
            self.execution_timeout_seconds
            if execution_timeout_seconds is None
            else execution_timeout_seconds
        )
        return timeout + self.WAIT_GRACE_SECONDS


def _settings(source: Mapping[str, str]) -> dict[str, Any]:
    """The settings both kinds of command share, from ``ORBITAL_BRIDGE_*`` variables."""
    settings: dict[str, Any] = {}
    if source.get("ORBITAL_BRIDGE_URL", "").strip():
        settings["url"] = env_text(source, "ORBITAL_BRIDGE_URL", "")
    integers = (
        ("ORBITAL_BRIDGE_EXECUTION_TIMEOUT", "execution_timeout_seconds"),
        ("ORBITAL_BRIDGE_MAX_RETRIES", "max_retries"),
        ("ORBITAL_BRIDGE_MAX_REQUEST_BYTES", "max_request_bytes"),
    )
    for env_name, field_name in integers:
        if source.get(env_name, "").strip():
            settings[field_name] = env_int(source, env_name, 0)
    numbers = (
        ("ORBITAL_BRIDGE_MAX_WAIT", "max_wait_seconds"),
        ("ORBITAL_BRIDGE_POLL_INTERVAL", "poll_interval_seconds"),
        ("ORBITAL_BRIDGE_REQUEST_TIMEOUT", "request_timeout_seconds"),
    )
    for env_name, field_name in numbers:
        if source.get(env_name, "").strip():
            settings[field_name] = env_float(source, env_name, None)
    return settings


def credential_path(source: Mapping[str, str]) -> Path:
    """The coordinator credential's file: ``ORBITAL_BRIDGE_CREDENTIAL_PATH``, ``~`` expanded
    with the environment's ``HOME``."""
    text = source.get(CREDENTIAL_VARIABLE, "").strip() or DEFAULT_CREDENTIAL_PATH
    if text == "~" or text.startswith("~/"):
        home = source.get("HOME", "").strip()
        return (Path(home) if home else Path.home()) / text[2:]
    return Path(text)
