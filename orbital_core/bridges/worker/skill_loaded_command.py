"""``orbital-report skill-loaded`` (R2 sections 6.4, 7.4): the worker's statement of the skill
revision it loaded. A statement, never evidence: the launcher's labels are unchanged by it."""

from __future__ import annotations

import argparse
from typing import Any


def skill_loaded_payload(args: argparse.Namespace) -> dict[str, Any]:
    return {"skill": args.skill, "revision": args.revision, "install_id": args.install_id}
