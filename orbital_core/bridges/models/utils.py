"""Helpers shared by the model types: ids, digests, times, canonical JSON and strict readers."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Collection, Mapping
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, TypeVar

TASK_ID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
UUID_PATTERN = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
EPOCH_PATTERN = re.compile(r"[0-9a-f]{32}")
EnumT = TypeVar("EnumT", bound=StrEnum)

TIME_PATTERN = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{1,6}))?Z"
)


def new_task_id() -> str:
    """Return a fresh task id: a canonical, lowercase UUID version 4."""
    return str(uuid.uuid4())


def new_id() -> str:
    """Return a fresh identifier (engagement, dispatch, transition, decision, command, ...).

    Every identifier ORBITAL allocates is a canonical, lowercase UUID version 4.
    """
    return str(uuid.uuid4())


def is_task_id(value: object) -> bool:
    """Return ``True`` if *value* is a canonical, lowercase UUID version 4."""
    return isinstance(value, str) and TASK_ID_PATTERN.fullmatch(value) is not None


def is_uuid(value: object) -> bool:
    """Return ``True`` if *value* is a canonical, lowercase RFC 9562 UUID (versions 1 to 8).

    Codex thread ids are version 7 and Claude session ids are allocated by either side, so the
    version is not fixed; the canonical text form is.
    """
    return isinstance(value, str) and UUID_PATTERN.fullmatch(value) is not None


def is_sha256(value: object) -> bool:
    """Return ``True`` if *value* is a lowercase hex SHA-256 digest."""
    return isinstance(value, str) and SHA256_PATTERN.fullmatch(value) is not None


def is_epoch(value: object) -> bool:
    """Return ``True`` if *value* is an authorization epoch: 128 bits as lowercase hex."""
    return isinstance(value, str) and EPOCH_PATTERN.fullmatch(value) is not None


def sha256_hex(data: bytes) -> str:
    """Lowercase hex SHA-256 of *data*."""
    return hashlib.sha256(data).hexdigest()


def text_sha256(text: str) -> str:
    """Lowercase hex SHA-256 of *text* encoded as UTF-8 (a lone surrogate is refused)."""
    return sha256_hex(encode_text(text))


def encode_text(text: str) -> bytes:
    """*text* as UTF-8; raise ``ValueError`` if it holds a lone surrogate."""
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("the text is not valid Unicode (it has a lone surrogate)") from None


def utc_now() -> datetime:
    """The current UTC time, truncated to whole milliseconds (the precision of records)."""
    now = datetime.now(UTC)
    return now.replace(microsecond=now.microsecond - now.microsecond % 1000)


def require_utc(moment: datetime, what: str) -> datetime:
    """Return *moment* if it is an aware UTC ``datetime``; raise ``ValueError`` otherwise."""
    if not isinstance(moment, datetime) or moment.utcoffset() != timedelta(0):
        raise ValueError(f"{what} must be an aware UTC datetime")
    return moment


def format_time(moment: datetime) -> str:
    """``YYYY-MM-DDTHH:MM:SS[.fff|.ffffff]Z``: exact, so :func:`parse_time` round-trips it."""
    moment = require_utc(moment, "the time").astimezone(UTC)
    text = moment.strftime("%Y-%m-%dT%H:%M:%S")
    micro = moment.microsecond
    if micro == 0:
        return text + "Z"
    if micro % 1000 == 0:
        return f"{text}.{micro // 1000:03d}Z"
    return f"{text}.{micro:06d}Z"


def parse_time(text: str, what: str = "time") -> datetime:
    """Strictly parse a UTC time in the form :func:`format_time` writes."""
    if not isinstance(text, str):
        raise ValueError(f"{what} must be a string")
    match = TIME_PATTERN.fullmatch(text)
    if match is None:
        raise ValueError(f"{what} must be a UTC time such as 2026-12-01T10:30:00Z, not {text!r}")
    year, month, day, hour, minute, second = (int(part) for part in match.groups()[:6])
    fraction = match.group(7) or ""
    micro = int(fraction.ljust(6, "0")) if fraction else 0
    try:
        return datetime(year, month, day, hour, minute, second, micro, tzinfo=UTC)
    except ValueError:
        raise ValueError(f"{what} {text!r} is not a valid date and time") from None


def _refuse_float(text: str) -> Any:
    raise ValueError(f"the number {text} is not an integer")


def _refuse_floats(document: object) -> None:
    pending = [document]
    while pending:
        value = pending.pop()
        if isinstance(value, float):
            raise ValueError(f"the number {value!r} is not an integer")
        if isinstance(value, Mapping):
            pending.extend(value.values())
        elif isinstance(value, list | tuple):
            pending.extend(value)


def canonical_json(document: Mapping[str, Any]) -> bytes:
    """Canonical JSON: sorted keys, no insignificant whitespace, UTF-8, integers only.

    These are the bytes that are signed, digested and compared byte for byte. A float (its
    spelling is not unique), NaN, infinity or a lone surrogate is refused with ``ValueError``.
    """
    _refuse_floats(document)
    try:
        text = json.dumps(
            document, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"the document cannot be encoded canonically ({exc})") from None
    return encode_text(text)


def decode_canonical_json(raw: bytes, what: str = "document") -> dict[str, Any]:
    """Decode a JSON object that must already be in canonical form (:func:`canonical_json`).

    Any other spelling of the same content (whitespace, key order, escapes, a duplicate key,
    a float) is refused, so the parsed fields are exactly what the bytes say.
    """
    if not isinstance(raw, bytes):
        raise ValueError(f"the {what} must be bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"the {what} is not valid UTF-8") from None
    try:
        document = json.loads(text, parse_float=_refuse_float)
    except json.JSONDecodeError as exc:
        raise ValueError(f"the {what} is not valid JSON ({exc.msg})") from None
    except ValueError as exc:
        raise ValueError(f"the {what} is not canonical JSON ({exc})") from None
    except RecursionError:
        raise ValueError(f"the {what} is nested too deeply") from None
    if not isinstance(document, dict):
        raise ValueError(f"the {what} is not a JSON object")
    if canonical_json(document) != raw:
        raise ValueError(f"the {what} is not in canonical form")
    return document


def require_object(value: object, what: str) -> Mapping[str, Any]:
    """Return *value* if it is a JSON object (``dict``); raise ``ValueError`` otherwise."""
    if not isinstance(value, dict):
        raise ValueError(f"{what} must be a JSON object")
    return value


def require_exact_keys(document: Mapping[str, Any], keys: frozenset[str], what: str) -> None:
    """Raise ``ValueError`` unless *document* has exactly *keys*."""
    present = set(document)
    missing = sorted(keys - present)
    unknown = sorted(present - keys)
    if missing:
        raise ValueError(f"{what} is missing {', '.join(missing)}")
    if unknown:
        raise ValueError(f"{what} has unknown key(s) {', '.join(unknown)}")


def require_keys(document: Mapping[str, Any], keys: Collection[str], what: str) -> None:
    """Raise ``ValueError`` if *document* lacks any of *keys*; other keys are ignored (D14)."""
    missing = sorted(set(keys) - set(document))
    if missing:
        raise ValueError(f"{what} is missing {', '.join(missing)}")


def read_str(document: Mapping[str, Any], key: str, what: str) -> str:
    """Return the string at *key*; raise ``ValueError`` if it is not a string."""
    value = document[key]
    if not isinstance(value, str):
        raise ValueError(f"{what}.{key} must be a string")
    return value


def read_text(document: Mapping[str, Any], key: str, what: str) -> str:
    """Return the non-blank string at *key*."""
    value = read_str(document, key, what)
    if not value.strip():
        raise ValueError(f"{what}.{key} must not be blank")
    return value


def read_optional_str(document: Mapping[str, Any], key: str, what: str) -> str | None:
    """Return the string or ``None`` at *key*; raise ``ValueError`` for any other type."""
    value = document[key]
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{what}.{key} must be a string or null")
    return value


def read_int(document: Mapping[str, Any], key: str, what: str) -> int:
    """Return the integer at *key*; booleans and floats are refused."""
    value = document[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{what}.{key} must be an integer")
    return value


def read_optional_int(document: Mapping[str, Any], key: str, what: str) -> int | None:
    """Return the integer or ``None`` at *key*."""
    if document[key] is None:
        return None
    return read_int(document, key, what)


def read_bool(document: Mapping[str, Any], key: str, what: str) -> bool:
    """Return the boolean at *key*."""
    value = document[key]
    if not isinstance(value, bool):
        raise ValueError(f"{what}.{key} must be true or false")
    return value


def read_list(document: Mapping[str, Any], key: str, what: str) -> list[Any]:
    """Return the JSON array at *key*."""
    value = document[key]
    if not isinstance(value, list):
        raise ValueError(f"{what}.{key} must be an array")
    return value


def read_str_list(document: Mapping[str, Any], key: str, what: str) -> list[str]:
    """Return the JSON array of strings at *key*."""
    values = read_list(document, key, what)
    if not all(isinstance(item, str) for item in values):
        raise ValueError(f"{what}.{key} must be an array of strings")
    return values


def read_int_list(document: Mapping[str, Any], key: str, what: str) -> list[int]:
    """Return the JSON array of integers at *key*."""
    values = read_list(document, key, what)
    if not all(isinstance(item, int) and not isinstance(item, bool) for item in values):
        raise ValueError(f"{what}.{key} must be an array of integers")
    return values


def read_object(document: Mapping[str, Any], key: str, what: str) -> Mapping[str, Any]:
    """Return the JSON object at *key*."""
    return require_object(document[key], f"{what}.{key}")


def read_optional_object(
    document: Mapping[str, Any], key: str, what: str
) -> Mapping[str, Any] | None:
    """Return the JSON object or ``None`` at *key*."""
    value = document[key]
    return None if value is None else require_object(value, f"{what}.{key}")


def read_uuid(document: Mapping[str, Any], key: str, what: str) -> str:
    """Return the canonical UUID at *key* (:func:`is_uuid`)."""
    value = read_str(document, key, what)
    if not is_uuid(value):
        raise ValueError(f"{what}.{key} must be a canonical, lowercase UUID")
    return value


def read_optional_uuid(document: Mapping[str, Any], key: str, what: str) -> str | None:
    """Return the canonical UUID or ``None`` at *key*."""
    if document[key] is None:
        return None
    return read_uuid(document, key, what)


def read_sha256(document: Mapping[str, Any], key: str, what: str) -> str:
    """Return the lowercase hex SHA-256 digest at *key*."""
    value = read_str(document, key, what)
    if not is_sha256(value):
        raise ValueError(f"{what}.{key} must be a lowercase hex SHA-256 digest")
    return value


def read_optional_sha256(document: Mapping[str, Any], key: str, what: str) -> str | None:
    """Return the SHA-256 digest or ``None`` at *key*."""
    if document[key] is None:
        return None
    return read_sha256(document, key, what)


def read_time(document: Mapping[str, Any], key: str, what: str) -> datetime:
    """Return the UTC time at *key* (:func:`parse_time`)."""
    return parse_time(read_str(document, key, what), f"{what}.{key}")


def read_optional_time(document: Mapping[str, Any], key: str, what: str) -> datetime | None:
    """Return the UTC time or ``None`` at *key*."""
    if document[key] is None:
        return None
    return read_time(document, key, what)


def read_enum(document: Mapping[str, Any], key: str, kind: type[EnumT], what: str) -> EnumT:
    """Return the member of *kind* named by the string at *key*."""
    value = read_str(document, key, what)
    try:
        return kind(value)
    except ValueError:
        raise ValueError(f"{what}.{key} {value!r} is not a known value") from None


def read_optional_enum(
    document: Mapping[str, Any], key: str, kind: type[EnumT], what: str
) -> EnumT | None:
    """Return the member of *kind* named at *key*, or ``None``."""
    if document[key] is None:
        return None
    return read_enum(document, key, kind, what)


def optional_time(moment: datetime | None) -> str | None:
    """:func:`format_time` of *moment*, or ``None``."""
    return None if moment is None else format_time(moment)


def check_uuid(value: object, what: str, *, optional: bool = False) -> None:
    """Raise ``ValueError`` unless *value* is a canonical UUID (or ``None`` when *optional*)."""
    if optional and value is None:
        return
    if not is_uuid(value):
        raise ValueError(f"{what} must be a canonical, lowercase UUID")


def check_time(value: object, what: str, *, optional: bool = False) -> None:
    """Raise ``ValueError`` unless *value* is an aware UTC ``datetime`` (or ``None``)."""
    if optional and value is None:
        return
    if not isinstance(value, datetime):
        raise ValueError(f"{what} must be a datetime")
    require_utc(value, what)


def check_non_negative_int(value: object, what: str) -> None:
    """Raise ``ValueError`` unless *value* is an integer of at least 0 (booleans refused)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{what} must be an integer of at least 0")
