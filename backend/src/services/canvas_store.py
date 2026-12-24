"""Versioned free-form canvas documents and immutable project-local media."""
from __future__ import annotations

import json
import re
import sqlite3
import time
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from services.canvas_tools import Kind, installed, tool_for, validate_params
from services.seedance import VideoChoice
from services.shot_design import MAX_SHOTS
from services.studio_assets import IMAGE_KEY, CardID
from services.studio_runtime import Conflict, StudioRuntime


SCHEMA = """
CREATE TABLE IF NOT EXISTS canvas_documents (
    project TEXT PRIMARY KEY, revision INTEGER NOT NULL, layout_revision INTEGER NOT NULL,
    document TEXT NOT NULL, layout TEXT NOT NULL, updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS canvas_media (
    project TEXT NOT NULL, id TEXT NOT NULL, asset TEXT NOT NULL, PRIMARY KEY(project, id)
);
CREATE TABLE IF NOT EXISTS canvas_runs (
    project TEXT NOT NULL, id TEXT NOT NULL, job TEXT NOT NULL UNIQUE,
    node TEXT NOT NULL, plan TEXT NOT NULL, status TEXT NOT NULL,
    detail TEXT NOT NULL, created TEXT NOT NULL, PRIMARY KEY(project, id)
);
CREATE INDEX IF NOT EXISTS canvas_run_project ON canvas_runs(project, created);
CREATE TABLE IF NOT EXISTS canvas_receipts (
    project TEXT NOT NULL, run TEXT NOT NULL, prompt_id TEXT NOT NULL,
    PRIMARY KEY(project, run)
);
"""

Ratio = Literal["16:9", "9:16", "1:1"]
Mode = Literal["first_frame_only", "first_last_frame", "reference_image"]
Coord = Annotated[float, Field(ge=-1_000_000, le=1_000_000)]
MAX_NODES = 500


class CanvasModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Point(CanvasModel):
    x: Coord
    y: Coord


class Viewport(Point):
    zoom: float = Field(ge=0.1, le=3)


class Layout(CanvasModel):
    positions: dict[CardID, Point] = Field(default_factory=dict, max_length=MAX_NODES)
    viewport: Viewport | None = None
    collapsed_groups: list[CardID] = Field(default_factory=list, max_length=250)


class Node(CanvasModel):
    id: CardID
    kind: Kind
    tool: str = Field(default="", max_length=80)
    tool_version: int = Field(default=1, ge=1, le=2**31 - 1)
    params: dict = Field(default_factory=dict, max_length=50)
    title: str = Field(min_length=1, max_length=80)
    prompt: str = Field(default="", max_length=6000)
    asset_id: CardID | None = None
    ratio: Ratio = "16:9"
    mode: Mode = "first_frame_only"
    duration: int = Field(default=5, ge=4, le=15)
    video_choice: VideoChoice | None = None
    group: CardID | None = None

    @model_validator(mode="after")
    def validate_tool(self):
        self.tool = self.tool or self.kind
        self.params = validate_params(self.tool, self.tool_version, self.kind, self.params)
        return self


class Edge(CanvasModel):
    source: CardID
    target: CardID
    # null means text (live) or a pending media input.
    asset_id: CardID | None = None


class Cut(CanvasModel):
    """Each occurrence pins a particular video, independent of its card and position."""
    id: CardID
    asset_id: CardID
    offset: float = Field(default=0, ge=0, lt=1800, multiple_of=.001)
    duration: float = Field(ge=1, le=1800, multiple_of=.001)


class Graph(CanvasModel):
    title: str = Field(min_length=1, max_length=80)
    nodes: list[Node] = Field(default_factory=list, max_length=MAX_NODES)
    edges: list[Edge] = Field(default_factory=list, max_length=3000)
    groups: dict[CardID, Annotated[str, Field(min_length=1, max_length=80)]] = Field(default_factory=dict, max_length=250)

    @model_validator(mode="after")
    def check_graph(self):
        nodes = {node.id: node for node in self.nodes}
        if len(nodes) != len(self.nodes):
            raise ValueError("画布节点编号重复")
        if not self.title.strip() or any(not n.title.strip() for n in self.nodes):
            raise ValueError("画布和节点名称不能为空")
        if any(n.group and n.group not in self.groups for n in self.nodes):
            raise ValueError("画布分组不存在")
        degrees = dict.fromkeys(nodes, 0)
        children = defaultdict(set)
        input_count = defaultdict(int)
        for edge in self.edges:
            src, dst = nodes.get(edge.source), nodes.get(edge.target)
            if not src or not dst or src.id == dst.id or dst.id in children[src.id]:
                raise ValueError("连线重复、连接自身或节点不存在")
            # Missing endpoints retain their archived wires, sealed against ordinary edits below.
            spec = installed(dst.tool, dst.tool_version)
            input_count[dst.id, src.kind] += 1
            if spec and input_count[dst.id, src.kind] > spec.inputs.get(src.kind, 0):
                raise ValueError("工具不支持此输入类型或已达到输入上限")
            if src.kind == "text" and edge.asset_id:
                raise ValueError("文字连线不能引用媒体")
            children[src.id].add(dst.id)
            degrees[dst.id] += 1
        queue = deque(k for k, count in degrees.items() if not count)
        while queue:
            for child in children[queue.popleft()]:
                degrees[child] -= 1
                if not degrees[child]:
                    queue.append(child)
        if any(degrees.values()):
            raise ValueError("画布不允许循环引用，请从原结果创建新分支")
        return self


class WorkflowTemplate(Graph):
    """Self-contained graph fragment. No media, cuts, jobs, credentials or nested templates."""
    id: CardID
    positions: dict[CardID, Point] = Field(max_length=MAX_NODES)

    @model_validator(mode="after")
    def check_fragment(self):
        if not self.nodes or set(self.positions) != {n.id for n in self.nodes}:
            raise ValueError("工作流模板缺少节点或位置")
        if any(n.asset_id for n in self.nodes) or any(e.asset_id for e in self.edges):
            raise ValueError("工作流模板不能保存原件引用")
        return self


class Document(Graph):
    schema_version: Literal[1] = 1
    cuts: list[Cut] = Field(default_factory=list, max_length=MAX_SHOTS)
    templates: list[WorkflowTemplate] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def check_collections(self):
        if len({cut.id for cut in self.cuts}) != len(self.cuts):
            raise ValueError("剪辑片段编号重复")
        if len({t.id for t in self.templates}) != len(self.templates):
            raise ValueError("工作流模板编号重复")
        if sum(len(t.nodes) for t in self.templates) > MAX_NODES:
            raise ValueError(f"模板合计最多保存 {MAX_NODES} 个节点")
        return self


class Asset(CanvasModel):
    id: CardID
    node_id: CardID
    name: str = Field(min_length=1, max_length=160)
    kind: Literal["image", "video"]
    origin: Literal["uploaded", "generated", "mock", "studio", "local"]
    tool: str = Field(default="", max_length=80)
    tool_version: int = Field(default=1, ge=1, le=2**31 - 1)
    params: dict = Field(default_factory=dict, max_length=50)
    created: str = Field(max_length=48)
    key: str = Field(default="", max_length=80)
    sha256: str = Field(default="", pattern=r"^(?:[a-f0-9]{64})?$")
    duration: float | None = Field(default=None, gt=0, le=1800)
    size: str = Field(default="", max_length=50)
    ratio: Ratio | None = None
    model: str = Field(default="", max_length=256)
    prompt: str = Field(default="", max_length=10000)
    inputs: list[CardID] = Field(default_factory=list, max_length=14)
    mode: Mode | None = None
    resolution: str = Field(default="", max_length=16)

    @model_validator(mode="after")
    def file_type(self):
        if self.tool:
            self.params = validate_params(self.tool, self.tool_version, self.kind, self.params)
        elif self.params:
            raise ValueError("未指定工具")
        if self.origin == "mock":
            if self.key or self.sha256:
                raise ValueError("模拟结果不能关联真实文件")
        elif self.kind == "image":
            if not re.fullmatch(IMAGE_KEY, self.key):
                raise ValueError("图片文件编号无效")
        elif not re.fullmatch(r"[a-f0-9]{32}\.(mp4|mov|mkv|webm)", self.key) or not self.sha256:
            raise ValueError("视频文件编号或校验值无效")
        return self


class LayoutChange(CanvasModel):
    revision: int = Field(ge=0)
    layout_revision: int = Field(ge=0)
    layout: Layout


class Change(LayoutChange):
    document: Document


def now():
    return datetime.now(timezone.utc).isoformat()


def _read_only_parts(document: dict):
    """Only stored projects and validated archives can introduce missing tools.

    Layout and group membership remain editable. Freeze each unavailable
    card's ordered inputs, but let installed tools reuse its saved outputs.
    """
    def unavailable(node):
        return installed(node["tool"], node["tool_version"]) is None

    nodes = {n["id"]: {k: v for k, v in n.items() if k != "group"}
             for n in document["nodes"] if unavailable(n)}
    inputs = defaultdict(list)
    for edge in document["edges"]:
        if edge["target"] in nodes:
            inputs[edge["target"]].append(edge)
    templates = {t["id"]: t for t in document["templates"] if any(unavailable(n) for n in t["nodes"])}
    return nodes, inputs, templates


def _validate_references(document: Document, layout: Layout, media: dict, originals: dict):
    if set(layout.positions) != {n.id for n in document.nodes}:
        raise ValueError("画布布局与节点清单不一致")
    collapsed = set(layout.collapsed_groups)
    if len(collapsed) != len(layout.collapsed_groups) or not collapsed.issubset(document.groups):
        raise ValueError("折叠的画布分组不存在或重复")
    for node in document.nodes:
        if node.asset_id and media.get(node.asset_id) != node.kind:
            raise ValueError("节点引用的媒体不在本项目中或类型不匹配")
    kinds = {n.id: n.kind for n in document.nodes}
    for edge in document.edges:
        if edge.asset_id and media.get(edge.asset_id) != kinds[edge.source]:
            raise ValueError("连线引用的素材版本不存在或类型错误")
    for cut in document.cuts:
        if not originals.get(cut.asset_id) or cut.offset + cut.duration > originals[cut.asset_id] + .001:
            raise ValueError("请使用当前项目的真实视频，并核对剪辑时长和入点")


class CanvasArchive(CanvasModel):
    document: Document
    layout: Layout
    assets: list[Asset]

    @model_validator(mode="after")
    def references(self):
        known = {}
        for asset in self.assets:
            spec = installed(asset.tool, asset.tool_version)
            # Even an unavailable tool may only refer to preceding project assets.
            limits = spec.inputs if spec else ({"image": 14, "video": 14} if asset.tool else {"image": 14})
            counts = Counter(known.get(k) for k in asset.inputs)
            if asset.id in known or any(n > limits.get(kind, 0) for kind, n in counts.items()):
                raise ValueError("画布产物重复或来源有误")
            known[asset.id] = asset.kind
        originals = {a.id: a.duration for a in self.assets if a.kind == "video" and a.key}
        _validate_references(self.document, self.layout, known, originals)
        return self


class CanvasStore:
    """The graph, layout and media history change independently of Studio revisions."""

    def __init__(self, runtime: StudioRuntime):
        self.runtime = runtime

    def recent(self):
        with self.runtime.db() as db:
            return [dict(row) for row in db.execute("""
                SELECT project AS id, json_extract(document,'$.title') AS title,
                    json_array_length(document,'$.nodes') AS count, updated
                FROM canvas_documents ORDER BY updated DESC
            """)]

    @staticmethod
    def read(db, project, title):
        row = db.execute("SELECT * FROM canvas_documents WHERE project=?", (project,)).fetchone()
        if not row:
            return dict(revision=0, layout_revision=0, document=Document(title=title).model_dump(),
                        layout=Layout().model_dump())
        return dict(revision=row["revision"], layout_revision=row["layout_revision"],
                    document=Document.model_validate_json(row["document"]).model_dump(),
                    layout=Layout.model_validate_json(row["layout"]).model_dump())

    def load(self, project, title):
        with self.runtime.db() as db:
            db.execute("BEGIN")
            return dict(**self.read(db, project, title), **self.history(db, project))

    def save(self, project: str, title: str, change: LayoutChange):
        with self.runtime.db(write=True) as db:
            old = self.read(db, project, title)
            if (change.revision, change.layout_revision) != (old["revision"], old["layout_revision"]):
                raise Conflict("画布已在其他窗口更新，本页草稿已保留。请先下载草稿再重新加载。")
            doc = change.document if isinstance(change, Change) else Document.model_validate(old["document"])
            current = doc.model_dump()
            if isinstance(change, Change) and _read_only_parts(current) != _read_only_parts(old["document"]):
                raise ValueError("缺少对应版本的工具，不能新增或改动只读节点、其输入或包含它的模板")
            known = dict(db.execute("SELECT id,json_extract(asset,'$.kind') FROM canvas_media WHERE project=?",
                                    (project,)))
            originals = dict(db.execute("""
                SELECT id,json_extract(asset,'$.duration') FROM canvas_media
                WHERE project=? AND json_extract(asset,'$.kind')='video' AND json_extract(asset,'$.key')!=''
            """, (project,))) if doc.cuts else {}
            _validate_references(doc, change.layout, known, originals)
            rev = change.revision + (current != old["document"])
            layout_rev = change.layout_revision + (change.layout.model_dump() != old["layout"])
            db.execute("""INSERT INTO canvas_documents VALUES (?,?,?,?,?,?)
                       ON CONFLICT(project) DO UPDATE SET revision=excluded.revision,
                       layout_revision=excluded.layout_revision, document=excluded.document,
                       layout=excluded.layout, updated=excluded.updated""",
                       (project, rev, layout_rev, doc.model_dump_json(), change.layout.model_dump_json(), now()))
            return dict(revision=rev, layout_revision=layout_rev)

    def check_upload_target(self, project, node_id):
        # New file drops precede their card's first save. For an existing card
        # enforce its version before accepting any bytes or linking Studio media.
        with self.runtime.db() as db:
            row = db.execute("""
                SELECT coalesce(nullif(json_extract(n.value,'$.tool'),''), json_extract(n.value,'$.kind')),
                       coalesce(json_extract(n.value,'$.tool_version'), 1)
                FROM canvas_documents d, json_each(d.document, '$.nodes') n
                WHERE d.project=? AND json_extract(n.value, '$.id')=?
            """, (project, node_id)).fetchone()
        if row:
            tool_for(row[0], row[1])

    @staticmethod
    def add(db, project, asset: Asset):
        db.execute("INSERT INTO canvas_media VALUES (?,?,?)", (project, asset.id, asset.model_dump_json()))

    @staticmethod
    def asset(db, project, identifier):
        row = db.execute("SELECT asset FROM canvas_media WHERE project=? AND id=?", (project, identifier)).fetchone()
        if not row:
            raise LookupError("找不到本项目中的素材版本")
        return Asset.model_validate_json(row[0])

    @staticmethod
    def history(db, project):
        media = [json.loads(row[0]) for row in db.execute(
            "SELECT asset FROM canvas_media WHERE project=? ORDER BY rowid", (project,))]
        runs = [dict(row) for row in db.execute("""
            SELECT r.id,r.node AS node_id,r.created,json_extract(r.plan,'$.real') AS real,
                   json_extract(r.plan,'$.name') AS name, json_extract(r.plan,'$.kind') AS kind,
                   json_extract(r.plan,'$.revision') AS revision, json_extract(r.plan,'$.tool') AS tool,
                   coalesce(json_extract(r.plan,'$.tool_version'), 1) AS tool_version,
                   json_extract(r.plan,'$.target.name') AS target,
                   (c.prompt_id IS NOT NULL AND r.status!='success' AND l.job IS NULL) AS recoverable,
                   CASE WHEN r.status='running' AND l.job IS NULL THEN 'failed' ELSE r.status END AS status,
                   CASE WHEN r.status='running' AND l.job IS NULL THEN '任务已中断，未自动重试，请核对任务与费用'
                        ELSE r.detail END AS detail
            FROM canvas_runs r LEFT JOIN studio_leases l ON r.job=l.job AND l.expires>?
            LEFT JOIN canvas_receipts c ON c.project=r.project AND c.run=r.id
            WHERE r.project=? ORDER BY r.created DESC LIMIT 100
        """, (time.time(), project))]
        for run in runs:
            if run["recoverable"] and not installed(run["tool"], run["tool_version"]):
                run["recoverable"] = 0
        return dict(assets=media, runs=runs)

    def archive(self, project, expected: tuple[int, int, int] | None = None, *, title="未命名画布"):
        with self.runtime.db() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT document,layout,revision,layout_revision FROM canvas_documents WHERE project=?",
                             (project,)).fetchone()
            if expected is not None:
                head = db.execute("SELECT max(revision) FROM revisions WHERE project=?", (project,)).fetchone()[0]
                if expected != (head, row["revision"] if row else 0, row["layout_revision"] if row else 0):
                    raise Conflict("项目或画布已更新，请刷新后重新导出")
            assets = [json.loads(a[0]) for a in db.execute(
                "SELECT asset FROM canvas_media WHERE project=? ORDER BY rowid", (project,))]
            if expected is None and not row and not assets:
                return None
            return CanvasArchive(document=json.loads(row[0]) if row else Document(title=title),
                                 layout=json.loads(row[1]) if row else Layout(), assets=assets).model_dump()

    @classmethod
    def restore(cls, db: sqlite3.Connection, project, archive: CanvasArchive):
        db.execute("INSERT INTO canvas_documents VALUES (?,?,?,?,?,?)",
                   (project, 1, 1, archive.document.model_dump_json(), archive.layout.model_dump_json(), now()))
        for asset in archive.assets:
            cls.add(db, project, asset)
