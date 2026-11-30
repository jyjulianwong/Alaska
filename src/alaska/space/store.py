"""Persistent space state: /data/space/state.json plus an append-only history.jsonl.

Semantics:
- The space starts as the persona's default and persists across chats, like a home:
  a lamp switched off stays off until someone switches it on, or the space is reset.
- Editing the persona's default (its fingerprint changes) re-baselines: the live
  state resets to the new default and the history records why. Editing the persona
  means "this is my home now".
- Every change records who made it (owner or assistant) and why.
- A change that would push the rendered space over `max_chars` is refused, so the
  always-in-context memory entry stays bounded.
"""

import json
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from alaska.space.default import digest_of
from alaska.space.state import Space, SpaceError, apply_changes, render

logger = logging.getLogger(__name__)

Actor = Literal["owner", "assistant", "system"]
ACTORS: tuple[str, ...] = ("owner", "assistant")


@dataclass
class Snapshot:
    space: Space
    updated_at: str  # ISO 8601, aware
    last_by: str
    last_reason: str


class SpaceStore:
    def __init__(
        self,
        space_dir: Path,
        load_default: Callable[[], Space],
        *,
        tz_name: str,
        max_chars: int,
        now: Callable[[], datetime],
    ) -> None:
        self._state_path = space_dir / "state.json"
        self._history_path = space_dir / "history.jsonl"
        self._load_default = load_default
        self._tz = ZoneInfo(tz_name)
        self._max_chars = max_chars
        self._now = now
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ reads

    def current(self) -> Snapshot:
        with self._lock:
            return self._load()

    def history(self, n: int = 10) -> list[dict[str, Any]]:
        if not self._history_path.exists():
            return []
        lines = self._history_path.read_text("utf-8").splitlines()
        return [json.loads(line) for line in lines[-max(1, min(n, 50)) :] if line.strip()]

    def memory_value(self, snapshot: Snapshot) -> str:
        """The always-in-context text for LibreChat's `space` memory entry."""
        when = datetime.fromisoformat(snapshot.updated_at).astimezone(self._tz)
        stamp = f"{when:%a} {when.day} {when:%b %H:%M}"
        if snapshot.last_by == "system":
            header = f"Your space right now ({snapshot.last_reason}, {stamp}):"
        else:
            header = (
                f"Your space right now (last change {stamp} by {snapshot.last_by}: "
                f"{snapshot.last_reason}):"
            )
        return f"{header}\n```yaml\n{render(snapshot.space)}\n```"

    # ----------------------------------------------------------------- writes

    def update(self, set_: list[str], remove: list[str], reason: str, by: str) -> Snapshot:
        if by not in ACTORS:
            raise SpaceError(f"`by` must be one of {', '.join(ACTORS)}, got {by!r}")
        reason = " ".join(reason.split())[:200]
        if not reason:
            raise SpaceError("say briefly what happened in `reason`")
        if not set_ and not remove:
            raise SpaceError("nothing to change: pass `set` and/or `remove`")
        with self._lock:
            current = self._load()
            result = apply_changes(current.space, set_, remove)
            if not result.changed:
                raise SpaceError(f"none of these exist: {', '.join(result.not_found)}")
            snapshot = Snapshot(result.space, self._stamp(), by, reason)
            size = len(self.memory_value(snapshot))
            if size > self._max_chars:
                raise SpaceError(
                    f"that would make the space {size} characters (limit {self._max_chars}). "
                    "Remove or shorten stale attributes in the same call."
                )
            self._save(snapshot, current_digest=self._digest_on_disk())
            self._log(
                {
                    "by": by,
                    "reason": reason,
                    "set": result.set,
                    "removed": result.removed,
                    **({"not_found": result.not_found} if result.not_found else {}),
                }
            )
            return snapshot

    def reset(self, reason: str, by: str = "owner") -> Snapshot:
        with self._lock:
            default = self._load_default()
            snapshot = Snapshot(default, self._stamp(), "system", f"reset to default: {reason}")
            self._save(snapshot, current_digest=digest_of(default))
            self._log({"by": by, "reason": f"reset to persona default: {reason}"})
            return snapshot

    # --------------------------------------------------------------- internal

    def _load(self) -> Snapshot:
        """Current state, (re)initialising from the persona default when needed."""
        default = self._load_default()
        default_digest = digest_of(default)
        if self._state_path.exists():
            data = json.loads(self._state_path.read_text("utf-8"))
            if data.get("default_digest") == default_digest:
                return Snapshot(
                    data["space"], data["updated_at"], data["last_by"], data["last_reason"]
                )
            reason = "persona default changed"
        else:
            reason = "persona default"
        snapshot = Snapshot(default, self._stamp(), "system", reason)
        self._save(snapshot, current_digest=default_digest)
        self._log({"by": "system", "reason": f"initialised from {reason}"})
        logger.info("space initialised", extra={"data": {"reason": reason}})
        return snapshot

    def _digest_on_disk(self) -> str:
        data = json.loads(self._state_path.read_text("utf-8"))
        return str(data["default_digest"])

    def _save(self, snapshot: Snapshot, current_digest: str) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "default_digest": current_digest,
            "updated_at": snapshot.updated_at,
            "last_by": snapshot.last_by,
            "last_reason": snapshot.last_reason,
            "space": snapshot.space,
        }
        tmp_path = self._state_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp_path.replace(self._state_path)

    def _log(self, entry: dict[str, Any]) -> None:
        self._history_path.parent.mkdir(parents=True, exist_ok=True)
        with self._history_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"at": self._stamp(), **entry}, ensure_ascii=False) + "\n")

    def _stamp(self) -> str:
        return self._now().astimezone(self._tz).isoformat(timespec="seconds")
