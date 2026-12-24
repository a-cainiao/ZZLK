"""Local, append-only project revisions. Compare-and-swap prevents lost edits."""
from __future__ import annotations

import json
import sqlite3
import time
import zlib
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from agents.creative_intent import creative_topic
from graphs.studio import Settings
from services.canvas_store import CanvasStore, SCHEMA as CANVAS_SCHEMA
from services.studio_runtime import CURRENT_JOB, SCHEMA, Conflict, StudioRuntime


def _title(title: str, request: str) -> str:
    """Clean only automatically derived titles. Explicit project names are user data."""
    if title in (request[:60], request[:80], request):
        return (creative_topic(request) or "未命名项目")[:60]
    return title


class StudioStore:
    def __init__(self, path: Path):
        self.path = path
        self.runtime = StudioRuntime(path)
        self.canvas = CanvasStore(self.runtime)
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._db()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS revisions (
                    project TEXT NOT NULL, revision INTEGER NOT NULL, label TEXT NOT NULL,
                    created TEXT NOT NULL, state BLOB NOT NULL,
                    PRIMARY KEY (project,revision)
                );
            """ + SCHEMA + CANVAS_SCHEMA)
            self.runtime.reap(db)

    def _db(self):
        return sqlite3.connect(self.path, timeout=10)

    def create(self, title: str, settings: Settings, *, canvas=None):
        state = dict(id=uuid4().hex, title=_title(title, settings.user_request), revision=-1,
                     settings=settings.model_dump(), origins={},
                     outputs={}, valid={}, logs=[], history=[], run=None, assets=[], locks={}, memory=[])
        return self.save(state, "新建项目", canvas=canvas)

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

    def get(self, project: str, revision: int | None = None, *, current_owner=False):
        with closing(self._db()) as db:
            row = db.execute("""
                SELECT state, (SELECT job FROM studio_leases WHERE project=? AND expires>?)
                FROM revisions WHERE project=? AND (? IS NULL OR revision=?)
                ORDER BY revision DESC LIMIT 1
            """, (project, time.time(), project, revision, revision)).fetchone()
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
            return (state, row[1]) if current_owner else state

    def versions(self, project: str):
        with closing(self._db()) as db:
            rows = db.execute("""
                SELECT revision,label,created FROM revisions
                WHERE project=? ORDER BY revision DESC
            """, (project,))
            return [dict(revision=r, label=l, created=t) for r, l, t in rows]

    def save(self, state: dict, label: str, *, dispatch=None, completed=None, resolution=None, finish=False,
             publish=None, canvas=None, canvas_revision=None):
        new = {**state, "revision": state["revision"] + 1}
        # A one-shot permission is valid for exactly one saved revision.
        # Only an explicitly accepted input event advances it to the next one.
        if (grant := (new.get("run") or {}).get("auto_delivery")) and grant["revision"] != new["revision"]:
            new["run"] = {key: value for key, value in new["run"].items() if key != "auto_delivery"}
        now = datetime.now(timezone.utc).isoformat()
        payload = json.dumps(new, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        # Initial records retain their JSON titles for fast listing. Repeated prompts,
        # trace entries and manifests compress well in later checkpoints. Old TEXT
        # records and new BLOB records may coexist in SQLite without a migration.
        if new["revision"] and len(payload) > 2048:
            payload = zlib.compress(payload.encode(), level=3)
        try:
            with closing(self._db()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                self.runtime.reap(db)
                self.runtime.check_owner(db, new["id"])
                if canvas_revision is not None:
                    found = db.execute("SELECT revision FROM canvas_documents WHERE project=?", (new["id"],)).fetchone()
                    if not found or found[0] != canvas_revision:
                        raise Conflict("画布剪辑草稿已变化，请重新预览")
                if dispatch:
                    self.runtime.claim(db, new["id"], **dispatch)
                if completed:
                    self.runtime.mark_done(db, CURRENT_JOB.get(), *completed)
                if resolution:
                    self.runtime.resolve(db, new["id"], *resolution)
                if finish:
                    self.runtime.release(db, CURRENT_JOB.get())
                db.execute("INSERT INTO revisions VALUES (?,?,?,?,?)",
                           (new["id"], new["revision"], label, now,
                            payload))
                if canvas is not None:
                    self.canvas.restore(db, new["id"], canvas)
                # Only short local renames belong here. Staging, verification,
                # and rollback of external files are the caller's responsibility.
                if publish:
                    publish()
        except sqlite3.IntegrityError as exc:
            raise Conflict("项目已更新，请刷新后使用最新版本") from exc
        return new
