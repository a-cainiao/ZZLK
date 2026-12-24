"""Durable dispatch, cost reservations and recovery for the local Studio database.

Rows here are operational state, not creative history. Restoring a project revision
never restores a lease, a signed confirmation or unspent quota.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Thread
from uuid import uuid4


class Conflict(Exception):
    """Another owner or a newer project revision won the write."""


class DispatchPaused(ValueError):
    """The user or a sibling step stopped the batch before a tool acquired its resource."""


SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_trials (
    project TEXT NOT NULL, id TEXT PRIMARY KEY, created REAL NOT NULL, result TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS studio_leases (
    project TEXT PRIMARY KEY, job TEXT UNIQUE NOT NULL,
    expires REAL NOT NULL, pause INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS studio_slots (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, resource TEXT NOT NULL, job TEXT NOT NULL,
    running INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS studio_slots_job ON studio_slots(job);
CREATE TABLE IF NOT EXISTS studio_dispatch (
    job TEXT PRIMARY KEY, project TEXT NOT NULL, goal TEXT NOT NULL, session TEXT NOT NULL,
    text_limit INTEGER, text_requests INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS studio_dispatch_goal ON studio_dispatch(goal);
CREATE TABLE IF NOT EXISTS studio_goal_limits (
    goal TEXT PRIMARY KEY, video_fen INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS media_operations (
    id TEXT PRIMARY KEY, project TEXT NOT NULL, session TEXT NOT NULL,
    goal TEXT NOT NULL, job TEXT NOT NULL, step TEXT NOT NULL, scene INTEGER NOT NULL,
    kind TEXT NOT NULL, units INTEGER NOT NULL, sent INTEGER NOT NULL DEFAULT 0,
    estimate INTEGER, actual INTEGER, status TEXT NOT NULL, external_id TEXT,
    request_digest TEXT NOT NULL, spec TEXT NOT NULL, files TEXT NOT NULL DEFAULT '[]',
    created REAL NOT NULL, updated REAL NOT NULL, note TEXT NOT NULL DEFAULT '',
    UNIQUE(job, step, scene)
);
CREATE INDEX IF NOT EXISTS studio_media_scope ON media_operations(project,status);
CREATE INDEX IF NOT EXISTS studio_media_session ON media_operations(session,status);
CREATE INDEX IF NOT EXISTS studio_media_goal ON media_operations(goal);
CREATE TABLE IF NOT EXISTS studio_clip_results (
    operation TEXT PRIMARY KEY, sha256 TEXT NOT NULL, actual_size TEXT, completion_tokens INTEGER
);
"""

LEASE_SECONDS = 60
COST_KEYS = ("images", "videos", "video_fen")
LABELS = {"images": "图片张数", "videos": "视频段数", "video_fen": "视频预算（分）"}
RESOURCES = {"text": 4, "image": 2, "video": 2, "speech": 2, "export": 1, "local": 4, "gpu": 1}
PENDING = ("sending", "unknown", "submitted", "stored")
CURRENT_JOB: ContextVar[str] = ContextVar("studio_job", default="")


def _env_limit(key: str, default: int | None = None) -> int | None:
    raw = os.environ.get(key, "").strip()
    if not raw:
        return default
    if not raw.isascii() or not raw.isdigit() or len(raw) > 10:
        raise ValueError(f"{key} 需要非负整数")
    return int(raw)


def _limits(prefix: str) -> dict:
    return {k: _env_limit(f"STUDIO_{prefix}_MAX_{k.upper()}") for k in COST_KEYS}


def fingerprint(data) -> str:
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class Charge:
    step: str
    scene: int
    kind: str
    units: int
    spec: dict
    estimate: int | None = 0


def plan_charges(plan, estimate: dict) -> list[Charge]:
    result = []
    if plan.real_images:
        for index in estimate["scopes"].get("generate_ref_images", []):
            frame = estimate["frame_plan"][index]
            result.append(Charge("generate_ref_images", index, "image", frame["count"],
                                 {"mode": frame["mode"], "ratio": plan.settings.ratio,
                                  "reuse_first_url": frame.get("reuse_first_url"),
                                  "model": estimate["models"].get("generate_ref_images", "")}))
    if plan.real_video:
        for item in estimate["video_plan"]["items"]:
            result.append(Charge("video_generation", item["scene_index"], "video", 1,
                                 item, item["estimated_fen"]))
    return result


def asset_charge(order) -> Charge:
    if hasattr(order, "estimate"):
        return Charge("asset_video", 0, "video", 1, order.model_dump(mode="json"), order.estimate["estimated_fen"])
    return Charge("asset_image", 0, "image", 1, order.model_dump(mode="json"))


def _amounts(charges: list[Charge]) -> dict:
    return dict(images=sum(c.units for c in charges if c.kind == "image"),
                videos=sum(c.units for c in charges if c.kind == "video"),
                video_fen=None if any(c.estimate is None for c in charges) else sum(c.estimate for c in charges))


def _usage(db, col: str, value: str) -> dict:
    # Unsent units are released at the end of the dispatch, including after a pause.
    row = db.execute(f"""
        SELECT coalesce(sum(CASE WHEN kind='image' THEN units ELSE 0 END),0),
               coalesce(sum(CASE WHEN kind='video' THEN units ELSE 0 END),0),
               coalesce(sum(coalesce(actual,estimate)),0),
               count(CASE WHEN kind='video' AND coalesce(actual,estimate) IS NULL THEN 1 END)
        FROM media_operations WHERE {col}=? AND status!='released'
    """, (value,)).fetchone()
    requests = db.execute(f"SELECT coalesce(sum(text_requests),0) FROM studio_dispatch WHERE {col}=?",
                          (value,)).fetchone()[0]
    return dict(images=row[0], videos=row[1], video_fen=row[2], unpriced=row[3], text_requests=requests)


class StudioRuntime:
    def __init__(self, path: Path):
        self.path = path
        self.session = os.getenv("STUDIO_BUDGET_SESSION", "").strip() or "default"

    @contextmanager
    def db(self, *, write=False):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            if write:
                db.execute("BEGIN IMMEDIATE")
                self.reap(db)
            yield db

    @staticmethod
    def reap(db):
        now = time.time()
        for (job,) in db.execute("SELECT job FROM studio_leases WHERE expires<=?", (now,)).fetchall():
            StudioRuntime.release(db, job)

    @staticmethod
    def release(db, job):
        # The worker may have died after sending an HTTP request. Never assume it was free.
        db.execute("""UPDATE media_operations
                      SET status=CASE WHEN sent=0 THEN 'released' ELSE 'unknown' END,
                          units=CASE WHEN sent=0 THEN units ELSE sent END, updated=?
                      WHERE job=? AND status IN ('reserved','sending')""", (time.time(), job))
        db.execute("DELETE FROM studio_slots WHERE job=?", (job,))
        db.execute("DELETE FROM studio_leases WHERE job=?", (job,))

    def active(self, project=None):
        with self.db() as db:
            return bool(db.execute("SELECT 1 FROM studio_leases WHERE expires>? AND (? IS NULL OR project=?)",
                                   (time.time(), project, project)).fetchone())

    @staticmethod
    def check_owner(db, project):
        lease = db.execute("SELECT job FROM studio_leases WHERE project=?", (project,)).fetchone()
        if (lease[0] if lease else "") != CURRENT_JOB.get():
            raise Conflict("项目正在运行或调度权已变更，请刷新后再试")

    def pause(self, project):
        with self.db(write=True) as db:
            return bool(db.execute("UPDATE studio_leases SET pause=1 WHERE project=?", (project,)).rowcount)

    def interrupted(self, job: str) -> bool:
        with self.db() as db:
            row = db.execute("SELECT pause FROM studio_leases WHERE job=? AND expires>?", (job, time.time())).fetchone()
            return row is None or bool(row[0])

    def unsettled(self, job: str) -> bool:
        with self.db() as db:
            return bool(db.execute("""SELECT 1 FROM media_operations WHERE job=?
                                  AND status IN ('sending','unknown','submitted','stored') LIMIT 1""",
                                   (job,)).fetchone())

    def pending_scenes(self, project: str) -> list[int]:
        """Show abandoned receipts on the canvas, never a healthy in-flight submission."""
        with self.db() as db:
            rows = db.execute("""
                SELECT DISTINCT scene FROM media_operations m
                WHERE m.project=? AND m.scene>0 AND m.status IN ('sending','unknown','submitted','stored')
                AND NOT EXISTS(SELECT 1 FROM studio_leases l WHERE l.job=m.job AND l.expires>?)
                ORDER BY scene
            """, (project, time.time()))
            return [r[0] for r in rows]

    def _report(self, db, project, charges, goal, ceilings):
        requested = _amounts(charges)
        errors, budgets = [], {}
        for scope, key, label, caps in (
            ("session", self.session, "累计", _limits("SESSION")),
            ("project", project, "项目", _limits("PROJECT")),
            ("goal", goal, "导演任务", ceilings or {}),
        ):
            if key is None:
                continue
            used = _usage(db, scope, key)
            budgets[scope] = dict(limits=caps, used=used)
            for k in COST_KEYS:
                limit = caps.get(k)
                if limit is None or requested[k] == 0:
                    continue
                if requested[k] is None or (k == "video_fen" and used["unpriced"]):
                    errors.append(f"{label}存在无法核价的视频，先核对费用再提交")
                elif used[k] + requested[k] > limit:
                    errors.append(f"{label}{LABELS[k]}上限 {limit}，已使用或预占 {used[k]}，本次需要 {requested[k]}，未提交")
        if charges:
            pending = db.execute("""SELECT step,scene,kind,status FROM media_operations
                               WHERE project=? AND status IN ('sending','unknown','submitted','stored')""",
                                 (project,)).fetchall()
            for row in pending:
                if any(c.step == row["step"] and c.scene == row["scene"] for c in charges):
                    errors.append("该镜头或素材有未核对的提交，请在「任务与费用」核对原任务，避免重复付费")
                    break
        return dict(budgets=budgets, requested=requested, errors=errors)

    def report(self, project, charges=(), goal=None, ceilings=None, *, read_only=False):
        with self.db(write=not read_only) as db:
            if read_only:
                # Inspect one consistent snapshot, without expiring reservations
                # (including other projects') or loading unrelated operations.
                db.execute("BEGIN")
                return self._report(db, project, charges, goal, ceilings)
            result = self._report(db, project, charges, goal, ceilings)
            result["operations"] = [dict(r) for r in db.execute("""
                SELECT id,job,goal,kind,step,scene,units,sent,status,estimate,actual,external_id,created,updated,
                       request_digest,note, json_array_length(files) AS saved
                FROM media_operations WHERE project=?
                ORDER BY status IN ('sending','unknown','submitted','stored') DESC, created DESC LIMIT 200
            """, (project,))]
            result["queue"] = [dict(r) for r in db.execute("""
                SELECT resource,running FROM studio_slots JOIN studio_leases USING(job)
                WHERE project=? ORDER BY seq""", (project,))]
            return result

    def claim(self, db, project, job, charges, goal=None, ceilings=None):
        """Called inside the same IMMEDIATE transaction as the first project snapshot."""
        self._lease(db, project, job)
        if charges:
            result = self._report(db, project, charges, goal, ceilings)
            if result["errors"]:
                raise ValueError("。".join(result["errors"]))
        now = time.time()
        db.execute("INSERT INTO studio_dispatch(job,project,goal,session,text_limit) VALUES(?,?,?,?,?)",
                   (job, project, goal or job, self.session, (ceilings or {}).get("text_requests")))
        if (ceilings or {}).get("video_fen") is not None:
            db.execute("""INSERT INTO studio_goal_limits(goal,video_fen) VALUES(?,?)
                          ON CONFLICT(goal) DO UPDATE SET video_fen=min(video_fen,excluded.video_fen)""",
                       (goal or job, ceilings["video_fen"]))
        for c in charges:
            db.execute("""INSERT INTO media_operations
                (id,project,session,goal,job,step,scene,kind,units,estimate,status,request_digest,spec,created,updated)
                VALUES (?,?,?,?,?,?,?,?,?,?,'reserved',?,?,?,?)""",
                       (uuid4().hex, project, self.session, goal or job, job, c.step, c.scene,
                        c.kind, c.units, c.estimate, fingerprint(c.spec), json.dumps(c.spec, ensure_ascii=False), now, now))

    def _lease(self, db, project, job):
        # Existing ownership permits a checkpoint write, never a second lease,
        # including a nested request in the same execution context.
        if db.execute("SELECT 1 FROM studio_leases WHERE project=?", (project,)).fetchone():
            raise Conflict("项目正在运行或调度权已变更，请刷新后再试")
        db.execute("INSERT INTO studio_leases(project,job,expires) VALUES(?,?,?)",
                   (project, job, time.time() + LEASE_SECONDS))

    @contextmanager
    def recovery_lease(self, project):
        """Serialize external retrieval and local reconciliation without reserving another request."""
        job = uuid4().hex
        with self.db(write=True) as db:
            self._lease(db, project, job)
        with self.ownership(job):
            yield

    def heartbeat(self, job):
        """Include time in the local worker queue in lease renewal."""
        done = Event()

        def pulse():
            while not done.wait(LEASE_SECONDS / 4):
                try:
                    with self.db(write=True) as db:
                        if not db.execute("UPDATE studio_leases SET expires=? WHERE job=?",
                                          (time.time() + LEASE_SECONDS, job)).rowcount:
                            return
                except sqlite3.OperationalError:
                    continue

        thread = Thread(target=pulse, name="studio-lease", daemon=True)
        thread.start()
        return done

    @contextmanager
    def ownership(self, job, heartbeat=None):
        done = heartbeat or self.heartbeat(job)
        token = CURRENT_JOB.set(job)
        try:
            yield
        finally:
            done.set()
            CURRENT_JOB.reset(token)
            with self.db(write=True) as db:
                self.release(db, job)

    @contextmanager
    def slot(self, job, resource, *, halted=None):
        """FIFO per resource, shared between processes using the same local database."""
        limit = _env_limit(f"STUDIO_WORKERS_{resource.upper()}", RESOURCES[resource])
        if not limit:
            raise ValueError("当前资源已停用")
        with self.db(write=True) as db:
            if not db.execute("SELECT 1 FROM studio_leases WHERE job=?", (job,)).fetchone():
                raise Conflict("任务已中断")
            seq = db.execute("INSERT INTO studio_slots(resource,job) VALUES(?,?)", (resource, job)).lastrowid
        waited = False
        try:
            while True:
                with self.db(write=True) as db:
                    lease = db.execute("""SELECT pause FROM studio_slots JOIN studio_leases USING(job)
                                          WHERE seq=? AND job=?""", (seq, job)).fetchone()
                    if not lease:
                        raise Conflict("任务调度权已失效")
                    if lease["pause"]:
                        raise DispatchPaused("排队时已暂停，本步骤尚未调用工具")
                    earlier = db.execute("SELECT count(*) FROM studio_slots WHERE resource=? AND seq<?",
                                         (resource, seq)).fetchone()[0]
                    # Let independent local work already ready in the same batch finish.
                    # A failed sibling must never leave work queued indefinitely or
                    # release a queued submission after the resource becomes available.
                    if halted is not None and halted.is_set() and (
                            waited or earlier >= limit or resource not in {"speech", "local"}):
                        raise DispatchPaused("并行步骤已停止，取消排队，尚未调用工具")
                    if earlier < limit:
                        db.execute("UPDATE studio_slots SET running=1 WHERE seq=?", (seq,))
                        break
                waited = True
                if halted is None:
                    time.sleep(.1)
                else:
                    halted.wait(.1)
            yield
        finally:
            with self.db(write=True) as db:
                db.execute("DELETE FROM studio_slots WHERE seq=?", (seq,))

    def find(self, project, operation):
        with self.db(write=True) as db:
            row = db.execute("SELECT * FROM media_operations WHERE project=? AND id=?", (project, operation)).fetchone()
            if not row:
                raise LookupError("本项目没有该操作记录")
            clip = db.execute("SELECT sha256,actual_size,completion_tokens FROM studio_clip_results WHERE operation=?",
                              (operation,)).fetchone()
            return {**dict(row), "spec": json.loads(row["spec"]), "files": json.loads(row["files"]),
                    "clip_result": {k: v for k, v in dict(clip or {}).items() if v is not None}}

    def resolve(self, db, project, operation, decision, note, actual, files, expected_status):
        if decision not in {"charged", "released", "done"}:
            raise ValueError("无效核对结论")
        # A late provider receipt can arrive after a worker lost ownership,
        # even while a new owner is comparing the bill. Never discard it.
        result = db.execute("""UPDATE media_operations SET status=?,updated=?,note=?,actual=coalesce(?,actual),
                               files=coalesce(?,files) WHERE id=? AND project=? AND status=? AND files=?
                               AND (status IN ('submitted','unknown','stored') OR
                                    (status='done' AND ?='charged' AND actual IS NULL AND kind='video'))""",
                            (decision, time.time(), note, actual, json.dumps(files) if files else None, operation, project,
                             expected_status, json.dumps(files), decision))
        if not result.rowcount:
            raise Conflict("该操作已更新或无需核对")

    def mark_done(self, db, job, step, scene):
        db.execute("""UPDATE media_operations SET status='done',updated=?
                      WHERE job=? AND step=? AND scene=? AND status IN ('stored','submitted','sending')""",
                   (time.time(), job, step, scene))

    @contextmanager
    def dispatch(self, job, step, scene, resource, *, halted=None):
        with self.slot(job, resource, halted=halted):
            current = Operation(self, job, step, scene)
            token = OPERATION.set(current)
            try:
                yield
            finally:
                OPERATION.reset(token)


@dataclass(frozen=True)
class Operation:
    runtime: StudioRuntime
    job: str
    step: str
    scene: int

    def before_text(self):
        """Count every specialist request, including critique and local repair loops."""
        with self.runtime.db(write=True) as db:
            row = db.execute("""SELECT goal,text_limit FROM studio_dispatch JOIN studio_leases USING(job)
                                WHERE job=? AND pause=0""", (self.job,)).fetchone()
            if not row:
                raise Conflict("项目已暂停或任务调度权已变更")
            used = db.execute("SELECT sum(text_requests) FROM studio_dispatch WHERE goal=?", (row["goal"],)).fetchone()[0]
            if row["text_limit"] is not None and used >= row["text_limit"]:
                raise ValueError("本次导演任务的文本请求额度已用完，未再次调用模型")
            db.execute("UPDATE studio_dispatch SET text_requests=text_requests+1 WHERE job=?", (self.job,))

    def before_send(self, kind, count):
        if type(count) is not int or count < 1:
            raise ValueError("生成请求数量无效")
        with self.runtime.db(write=True) as db:
            if kind == "video":
                # The first clip can cost more than its quote. Check again before
                # every later submission, including reservations on other workers.
                row = db.execute("""SELECT project,session,goal,video_fen FROM studio_dispatch
                                    LEFT JOIN studio_goal_limits USING(goal) WHERE job=?""",
                                 (self.job,)).fetchone()
                if not row:
                    raise Conflict("找不到本次提交记录")
                for scope, limit in (("goal", row["video_fen"]),
                                     ("project", _env_limit("STUDIO_PROJECT_MAX_VIDEO_FEN")),
                                     ("session", _env_limit("STUDIO_SESSION_MAX_VIDEO_FEN"))):
                    if limit is not None:
                        usage = _usage(db, scope, row[scope])
                        if usage["unpriced"] or usage["video_fen"] > limit:
                            raise ValueError("视频已用和预占费用超过累计预算，已停止后续提交，请核对实际费用")
            ok = db.execute("""UPDATE media_operations SET status='sending',sent=sent+?,updated=? WHERE
                    job=? AND step=? AND scene=? AND kind=? AND sent+?<=units AND status IN ('reserved','sending')
                    AND EXISTS(SELECT 1 FROM studio_leases WHERE job=? AND pause=0)""",
                            (count, time.time(), self.job, self.step, self.scene, kind, count, self.job))
            if ok.rowcount != 1:
                raise ValueError("本次生成未取得有效预占额度或任务已暂停，已拦截提交")

    def received(self, external_id):
        if not external_id or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,200}", str(external_id)):
            raise ValueError("供应商回执异常，请核对原任务")
        with self.runtime.db(write=True) as db:
            result = db.execute("""UPDATE media_operations SET status='submitted',external_id=?,updated=?
                       WHERE job=? AND step=? AND scene=? AND status IN ('sending','unknown')
                       AND kind='video' AND sent=1 AND external_id IS NULL""",
                                (str(external_id), time.time(), self.job, self.step, self.scene))
            if result.rowcount != 1:
                raise Conflict("未找到有效的视频提交，请核对原任务")

    def saved(self, uri, actual=None, *, clip_result=None):
        if not uri.startswith(("studio-clip://", "studio-reference://")):
            raise ValueError("不能保存项目外的文件地址")
        with self.runtime.db(write=True) as db:
            kind = "video" if uri.startswith("studio-clip://") else "image"
            row = db.execute("""SELECT id,units,files,status,spec FROM media_operations
                          WHERE job=? AND step=? AND scene=? AND kind=? AND sent>json_array_length(files)
                          AND ((kind='image' AND status IN ('sending','unknown'))
                            OR (kind='video' AND status='submitted'))""",
                             (self.job, self.step, self.scene, kind)).fetchone()
            if not row:
                raise Conflict("当前提交状态已改变")
            if clip_result is not None:
                if not uri.startswith("studio-clip://") or not re.fullmatch("[0-9a-f]{64}", clip_result.get("sha256", "")):
                    raise ValueError("视频缺少文件校验值")
                db.execute("INSERT INTO studio_clip_results(operation,sha256,actual_size,completion_tokens) VALUES(?,?,?,?)",
                           (row["id"], clip_result["sha256"], clip_result.get("actual_size"),
                            clip_result.get("completion_tokens")))
            files = [*json.loads(row["files"]), uri]
            # Release returns any unsent units to the budget. One delivered
            # first frame still cannot satisfy the original two-frame request.
            units = row["units"]
            if row["status"] == "unknown":
                spec = json.loads(row["spec"])
                if spec.get("mode") == "first_last_frame" and not spec.get("reuse_first_url"):
                    units = 2
            status = "stored" if len(files) == units else row["status"]
            db.execute("UPDATE media_operations SET files=?,status=?,actual=?,updated=? WHERE id=?",
                       (json.dumps(files), status, actual, time.time(), row["id"]))


OPERATION: ContextVar[Operation | None] = ContextVar("media_operation", default=None)


def current_operation() -> Operation | None:
    return OPERATION.get()
