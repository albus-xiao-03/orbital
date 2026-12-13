"""``orbital-report reply-used`` (R2 sections 6.3, 7.4): the worker's statement that it used a
reply, and how. Advisory: it establishes the receipt's ``used`` level and says nothing of
the reply's acknowledgement. The reply must be one delivered to the task
(``404 reply_not_found`` otherwise)."""

from __future__ import annotations

import argparse
from typing import Any


def reply_used_payload(args: argparse.Namespace) -> dict[str, Any]:
    return {"reply_id": args.reply, "summary": args.summary}
