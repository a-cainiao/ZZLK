"""Local, append-only project revisions. Compare-and-swap prevents lost edits."""
from __future__ import annotations

import json
import sqlite3
import zlib
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from agents.creative_intent import creative_topic
from graphs.studio import Settings


def _title(title: str, request: str) -> str:
    """Clean only automatically derived titles. Explicit project names are user data."""
    if title in (request[:60], request[:80], request):
        return (creative_topic(request) or "未命名项目")[:60]
    return title


class Conflict(Exception):
    pass


class StudioStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._db()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS revisions (
                    project TEXT NOT NULL, revision INTEGER NOT NULL, label TEXT NOT NULL,
                    created TEXT NOT NULL, state BLOB NOT NULL,
                    PRIMARY KEY (project,revision)
                );
            """)

    def _db(self):
        return sqlite3.connect(self.path, timeout=10)

    def create(self, title: str, settings: Settings):
        state = dict(id=uuid4().hex, title=_title(title, settings.user_request), revision=-1,
                     settings=settings.model_dump(), origins={},
                     outputs={}, valid={}, logs=[], history=[], run=None, assets=[], locks={}, memory=[])
        return self.save(state, "新建项目")

    def projects(self):
        with closing(self._db()) as db:
            rows = db.execute("""
                SELECT initial.project, json_extract(initial.state,'$.title'),
                       json_extract(initial.state,'$.settings.user_request'), latest.updated
                FROM revisions AS initial JOIN (
                    SELECT project, MAX(created) AS updated FROM revisions GROUP BY project
                ) AS latest ON initial.project=latest.project
                WHERE initial.revision=0 ORDER BY latest.updated DESC
            """)
            return [dict(id=k, title=_title(t, request or ""), updated=ts) for k, t, request, ts in rows]

    def get(self, project: str, revision: int | None = None):
        with closing(self._db()) as db:
            row = db.execute("""
                SELECT state FROM revisions WHERE project=? AND (? IS NULL OR revision=?)
                ORDER BY revision DESC LIMIT 1
            """, (project, revision, revision)).fetchone()
            if not row:
                raise LookupError("项目或版本不存在")
            payload = row[0]
            state = json.loads(zlib.decompress(payload) if isinstance(payload, bytes) else payload)
            state.setdefault("assets", [])
            state.setdefault("locks", {})
            state.setdefault("memory", [])
            state["settings"] = Settings.model_validate(state["settings"]).model_dump()
            state["title"] = _title(state["title"], state["settings"]["user_request"])
            state.setdefault("origins", {})
            return state

    def versions(self, project: str):
        with closing(self._db()) as db:
            rows = db.execute("""
                SELECT revision,label,created FROM revisions
                WHERE project=? ORDER BY revision DESC
            """, (project,))
            return [dict(revision=r, label=l, created=t) for r, l, t in rows]

    def save(self, state: dict, label: str):
        new = {**state, "revision": state["revision"] + 1}
        now = datetime.now(timezone.utc).isoformat()
        payload = json.dumps(new, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        # Initial records retain their JSON titles for fast listing. Repeated prompts,
        # trace entries and manifests compress well in later checkpoints. Old TEXT
        # records and new BLOB records may coexist in SQLite without a migration.
        if new["revision"] and len(payload) > 2048:
            payload = zlib.compress(payload.encode(), level=3)
        try:
            with closing(self._db()) as db, db:
                db.execute("INSERT INTO revisions VALUES (?,?,?,?,?)",
                           (new["id"], new["revision"], label, now,
                            payload))
        except sqlite3.IntegrityError as exc:
            raise Conflict("项目已更新，请刷新后使用最新版本") from exc
        return new
