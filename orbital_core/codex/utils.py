"""The relay's reading of a command thread C's model emitted: the attested form (plan R1a 7.5).

On a thread-bound engagement a mutating command is admitted only if C's model emitted it as
one shell call of the form::

    orbital-bridge <command> <options> - --heredoc <<'ORBITAL_BRIEF_<32 hex digits>'
    <input lines>
    ORBITAL_BRIEF_<32 hex digits>

or, for ``propose withdraw``, the command line alone. Codex reports the call as the
``command`` string of a ``commandExecution`` item: the script itself, or the script inside one
``bash -lc`` / ``bash -c`` / ``sh -c`` / ``zsh -lc`` wrapper (POSIX-quoted). Only this form is
read: the command line with a strict subset of POSIX shell quoting (plain words, single
quotes, and double quotes without any expansion), the body up to the delimiter line, and
nothing after it. Anything a shell could expand, redirect, chain or substitute makes the
command unreadable, so it yields no attestation, and the CLI's digest of what actually ran
never matches one it should not.
"""

from __future__ import annotations

import re
import shlex
import string
from dataclasses import dataclass
from pathlib import PurePosixPath

from orbital_core.bridges.models.attestation import PROGRAM, AttestedContent, apply_heredoc_rule

RELEASE = "R1a"
RELAY_SERVICE = "orbital-codex"
DELIMITER_PATTERN = re.compile(r"ORBITAL_BRIEF_[0-9a-f]{32}")
_HEREDOC_LINE = re.compile(
    r"^(?P<command>.*?)[ \t]+<<[ \t]*'(?P<delimiter>ORBITAL_BRIEF_[0-9a-f]{32})'[ \t]*$"
)
_PLAIN = frozenset(string.ascii_letters + string.digits + "_./:=@%+,-")
_NOT_IN_DOUBLE_QUOTES = frozenset('"$`\\!')
_WRAPPER_SHELLS = frozenset({"bash", "sh", "zsh"})
_WRAPPER_FLAGS = frozenset({"-c", "-lc"})
HEREDOC_FORM = "heredoc"
LINE_FORM = "line"


@dataclass(frozen=True, slots=True)
class AttestedCommand:
    """A command read in the attested form: its content and which form it took."""

    content: AttestedContent
    form: str
    delimiter: str | None


def split_words(line: str) -> list[str] | None:
    """The words of *line* as a shell passes them to a program, or ``None`` if the line uses
    anything beyond plain words, single quotes and expansion-free double quotes."""
    words: list[str] = []
    index = 0
    length = len(line)
    while index < length:
        if line[index] in " \t":
            index += 1
            continue
        parts: list[str] = []
        while index < length and line[index] not in " \t":
            char = line[index]
            if char == "'":
                end = line.find("'", index + 1)
                if end < 0:
                    return None
                parts.append(line[index + 1 : end])
                index = end + 1
            elif char == '"':
                end = line.find('"', index + 1)
                if end < 0:
                    return None
                inner = line[index + 1 : end]
                if any(c in _NOT_IN_DOUBLE_QUOTES for c in inner) or "\n" in inner:
                    return None
                parts.append(inner)
                index = end + 1
            elif char in _PLAIN:
                parts.append(char)
                index += 1
            else:
                return None
        words.append("".join(parts))
    return words


def unwrap_shell(command: str) -> str:
    """The script of a single ``bash -lc``, ``bash -c``, ``sh -c`` or ``zsh -lc`` call, or
    *command* itself when it is not one."""
    first = command.split(None, 1)[0] if command.strip() else ""
    if PurePosixPath(first).name not in _WRAPPER_SHELLS:
        return command
    try:
        tokens = shlex.split(command, posix=True)
    except ValueError:
        return command
    if (
        len(tokens) == 3
        and PurePosixPath(tokens[0]).name in _WRAPPER_SHELLS
        and tokens[1] in _WRAPPER_FLAGS
    ):
        return tokens[2]
    return command


def read_attested_command(command: str) -> AttestedCommand | None:
    """Read a ``commandExecution`` item's command; ``None`` unless it is the attested form."""
    script = unwrap_shell(command)
    first, newline, rest = script.partition("\n")
    match = _HEREDOC_LINE.match(first)
    if match is None:
        if newline and rest:
            return None
        words = split_words(first)
        body = None
        delimiter = None
        form = LINE_FORM
    else:
        if not newline:
            return None
        delimiter = match.group("delimiter")
        lines = rest.split("\n")
        try:
            end = lines.index(delimiter)
        except ValueError:
            return None
        if lines[end + 1 :] not in ([], [""]):
            return None
        words = split_words(match.group("command"))
        if words is None or "--heredoc" not in words or "-" not in words:
            return None
        body = apply_heredoc_rule("".join(f"{line}\n" for line in lines[:end]).encode("utf-8"))
        form = HEREDOC_FORM
    if not words or words[0] != PROGRAM:
        return None
    try:
        content = AttestedContent.from_argv(words[1:], body)
    except ValueError:
        return None
    return AttestedCommand(content, form, delimiter)
