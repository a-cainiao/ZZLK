"""Plan and confirm replacements for missing, rejected or unreadable shots."""
from __future__ import annotations

import re
from collections import deque
from itertools import islice
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from agents.shot_scope import normalize, scene_indexes
from services.shot_design import MAX_SHOTS
from services.studio_assets import CardID
from services.studio_choices import (
    ClipSelection, available_clip, clip_id, clip_matches, intact_clip, prepare_adoption, requested_offset, used_sources,
)
from services.studio_edit import film_shots
from services.studio_runtime import Conflict, fingerprint


Shot = Annotated[int, Field(ge=1, le=MAX_SHOTS)]
Offset = Annotated[float, Field(ge=0, le=1800, allow_inf_nan=False)]
Target = Literal["missing", "rejected", "failed", "issues"]


class ShotChoice(BaseModel):
    """Override the source in-point and optionally reserve one existing candidate."""
    model_config = ConfigDict(extra="forbid", strict=True)
    scene_index: Shot
    offset: Offset
    clip_id: CardID | None = None


class ShotSource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    scene_index: Shot
    clip_id: CardID


class MatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0)
    scene_indexes: list[Shot] = Field(default_factory=list, max_length=MAX_SHOTS)
    target: Target = "missing"
    offset: Offset = 0
    overrides: list[ShotChoice] = Field(default_factory=list, max_length=MAX_SHOTS)
    preferred: list[ShotSource] = Field(default_factory=list, max_length=MAX_SHOTS)


class ConfirmedClip(ShotSource):
    offset: Offset = 0
    receipt: str = Field(pattern=r"^[a-f0-9]{64}$")


class BatchAdoption(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0)
    items: list[ConfirmedClip] = Field(min_length=1, max_length=MAX_SHOTS)
    target: Target = "missing"


_IN_POINT = re.compile(
    r"(?:^|[，,。；;])第(\d{1,3})(?:个)?(?:镜头?|分镜)(?:的?候选短片)?"
    r"(?:从|入点(?:为|是|设为|[：:])?)第?(\d{1,4}(?:\.\d{1,3})?)秒(?:开始|起)?(?=[，,。；;！!]|$)"
)


def _batch_scope(text, selection):
    # Consume explicit in-point clauses before resolving the batch's actual
    # shot filter. A timecode must never add a shot to a narrower selection.
    overrides = [ShotChoice(scene_index=int(m[1]), offset=float(m[2])) for m in _IN_POINT.finditer(text)]
    base = _IN_POINT.sub("，", text)
    if re.search(r"(?:镜头?|分镜)(?:的?候选短片)?(?:从第?[+\-\d.]|入点)", base):
        raise ValueError("请逐镜指定入点，例如“第 1 镜从 0.5 秒开始，第 2 镜从 1 秒开始”")
    ids = scene_indexes(base)
    if re.search("选中|所选|选区", base):
        if not selection:
            raise ValueError("请先在分镜条选择要匹配的镜头")
        if set(ids) - set(selection):
            raise ValueError("指定镜号超出画布选区，请核对匹配范围")
        ids = ids or selection
    elif not ids and overrides and not re.search("全片|全部镜头|所有镜头|其余镜头|其他镜头", base):
        ids = [item.scene_index for item in overrides]
    return ids, overrides, base


def match_command(message, revision, selection):
    text = normalize(message)
    if (not re.search("候选短片|候选视频|素材短片|候选片", text)
            or not re.search("匹配|推荐|分配|挑选|补齐|补全|填补|替换|换掉", text)
            or re.search("不匹配|不推荐|取消|如何|怎么|不要.{0,3}(?:匹配|推荐|采用|替换)|别.{0,3}匹配", text)):
        return None
    rejected = bool(re.search("退回|驳回|审片未通过", text))
    failed = bool(re.search("(?:文件|解码|质检|检查)(?:检查)?(?:异常|失败|未通过)|无法解码", text))
    target = ("issues" if (rejected and failed) or "问题镜头" in text else
              "rejected" if rejected else "failed" if failed else "missing")
    if target == "missing" and re.search("替换|换掉", text) and not re.search("匹配|推荐|补齐|补全", text):
        return None  # Explicit single clip adoption has a separate preview.
    if target != "missing" and re.search("除了?|跳过|不要动|不换|别动|不要替换", text):
        raise ValueError("请只指定要处理的镜号或问题类型，批量换片不接受排除条件")
    ids, overrides, base = _batch_scope(text, selection)
    if (target == "missing" and not overrides and not re.search("选中|所选|选区", text) and
            (len(ids) == 1 or not ids and not re.search("自动|批量|全片|逐镜|各镜|每一?镜|缺|补齐|补全|全部|所有", text))):
        return None
    if re.search(r"重复用|复用同一|排除|除了|跳过第|不要第|别动|不要动|不换", text):
        raise ValueError("批量推荐会匹配不同短片。请只指定要处理的镜号，或逐镜选择复用方式")
    return MatchRequest(revision=revision, scene_indexes=ids, target=target, offset=requested_offset(base),
                        overrides=overrides)


def _issues(root, state):
    """Only current failures may open an existing take for a batch replacement."""
    issues = {}
    for row in state["outputs"].get("video_generation", []):
        i = row["scene_index"]
        if i not in state["valid"].get("video_generation", []):
            continue
        review = row.get("review") or {}
        if review.get("verdict") == "rejected":
            issues[i] = {"rejected": "人工退回 · " + review.get("note", "")}
        if row["video_url"].startswith("studio-clip://") and not intact_clip(root, state["id"], row):
            issues.setdefault(i, {})["failed"] = "原片缺失或内容变化，可先检查工程文件并补回原件"
    for row in state["outputs"].get("quality_check", []):
        i = row["scene_index"]
        if i in state["valid"].get("quality_check", []) and row.get("file_status") == "failed":
            issues.setdefault(i, {})["failed"] = "文件检查失败 · " + "、".join(row.get("warnings", [])[:3])
    return issues


def _eligibility(root, state, ids, target, issues):
    current = {r["scene_index"]: r for r in state["outputs"].get("video_generation", [])}
    locked = state.get("locks", {}).get("video_generation", [])
    cuts = (state.get("edit_decision") or {}).get("cuts", [])
    skipped = {}
    for i in ids:
        row = current.get(i, {})
        if i not in state["valid"].get("storyboard", []):
            skipped[i] = "没有有效分镜"
        elif i in locked:
            skipped[i] = "已锁定"
        elif target != "missing" and (i not in issues or target != "issues" and target not in issues[i]):
            skipped[i] = "未发现指定的退回或文件异常，保留当前版本"
        elif target == "missing" and available_clip(root, state["id"], row.get("video_url", "")):
            skipped[i] = "保留已有原片" if i in state["valid"].get("video_generation", []) else "旧原片待确认"
        elif any(c["version_id"] != row.get("version_id") for c in cuts if c["scene_index"] == i):
            skipped[i] = "剪辑引用的版本已变更，请先在剪辑台处理"
    return skipped


def _prepare(root, state, i, candidate, probes, target, issues, offset):
    choice = ClipSelection(revision=state["revision"], scene_index=i, clip_id=candidate, offset=offset)
    row, view = prepare_adoption(root, state, choice, probes=probes, batch=True)
    if view.get("edit_issue"):
        raise ValueError(view["edit_issue"])
    cuts = [c for c in (state.get("edit_decision") or {}).get("cuts", []) if c["scene_index"] == i]
    if target != "missing":
        prior = next(r for r in state["outputs"]["video_generation"] if r["scene_index"] == i)
        retired = [r for r in state.get("video_versions", []) if r["scene_index"] == i and
                   (r.get("review") or {}).get("verdict") == "rejected"]
        if any(row["video_url"] == old["video_url"] or row["sha256"] in
               (old.get("sha256"), (old.get("review") or {}).get("sha256")) for old in [prior, *retired]):
            raise ValueError("候选与当前或曾被退回的原片相同，请选择其他短片")
        view.update(issue="。".join(issues[i].values()))
    view.update(cuts=cuts, receipt=fingerprint([target, view["receipt"], cuts, view.get("edit_changes"), view.get("issue")]))
    return row, view


def _allocate(choices, preferred=None):
    """Maximum weight matching. One extra filled shot outweighs every card preference."""
    if preferred:
        # An equally good allocation should leave checked shots undisturbed.
        # A single additional matching card outweighs every such tie-breaker.
        scale = 1 + len(preferred)
        choices = {i: {uri: {"count": m["count"] * scale + int(m["clip_id"] == preferred.get(i))}
                       for uri, m in options.items()} for i, options in choices.items()}
    bonus = 1 + sum(max((m["count"] for m in options.values()), default=0) for options in choices.values())
    assigned = {}
    for new in choices:
        # Add one shot to the optimal assignment so far. An occupied source can
        # be freed by reassigning its owner, including through a chain of swaps.
        owners = {uri: i for i, uri in assigned.items()}
        gains, previous, queue = {new: 0}, {}, deque([new])
        best, last, free = 0, new, None
        while queue:
            i = queue.popleft()
            if gains[i] > best:  # Same coverage, stronger material match.
                best, last, free = gains[i], i, None
            for uri, match in choices[i].items():
                gain = gains[i] + bonus + match["count"]
                owner = owners.get(uri)
                if owner is None:
                    if gain > best:
                        best, last, free = gain, i, uri
                    continue
                gain -= bonus + choices[owner][uri]["count"]
                if owner not in gains or gain > gains[owner]:
                    gains[owner] = gain
                    previous[owner] = i, uri
                    queue.append(owner)
        while True:
            if free is None:
                assigned.pop(last, None)
            else:
                assigned[last] = free
            if last == new:
                break
            last, free = previous[last]
    return assigned


def recommend(root: Path, state: dict, request: MatchRequest):
    """Plan the whole batch, then reassign if a selected file fails its local probe."""
    if not state["valid"].get("storyboard"):
        raise ValueError("请先建立分镜，再匹配候选短片")
    ids = sorted(set(request.scene_indexes or film_shots(state)))
    overrides = {item.scene_index: item for item in request.overrides}
    if len(overrides) != len(request.overrides):
        raise ValueError("同一镜头只能指定一次入点和候选短片，请合并后重试")
    if overrides.keys() - set(ids):
        raise ValueError("指定入点的镜头超出本批匹配范围，请核对镜号和选区")
    preferred = {item.scene_index: item.clip_id for item in request.preferred}
    if len(preferred) != len(request.preferred) or preferred.keys() - set(ids):
        raise ValueError("原勾选镜头重复或超出本批匹配范围，请重新选择")
    issues = _issues(root, state)
    skipped = _eligibility(root, state, ids, request.target, issues)
    taken = used_sources(root, state)
    clips = {clip_id(c): c for c in state.get("asset_clips", [])}
    # Older candidates have only a URL. Learn their content identity when
    # probed and reallocate if two apparently distinct files are identical.
    identities = {k: c.get("sha256") or c["video_url"] for k, c in clips.items()}
    reserved = {}
    for i, item in overrides.items():
        if not item.clip_id:
            continue
        if i in skipped:
            raise ValueError(f"第 {i} 镜{skipped[i]}，无法指定候选短片")
        clip = clips.get(item.clip_id)
        if not clip:
            raise ValueError(f"第 {i} 镜找不到指定候选短片")
        uri = identities[item.clip_id]
        if uri in taken or clip["video_url"] in taken or uri in reserved:
            raise ValueError(f"第 {i} 镜指定短片已用于其他镜头，请选择本批未用的短片")
        reserved[uri] = i
    matches = clip_matches(root, state, limit=None)
    choices = {i: {} for i in ids if i not in skipped}
    for i, options in choices.items():
        selected = overrides[i].clip_id if i in overrides else None
        for match in matches.get(i, []):
            uri = identities[match["clip_id"]]
            if selected and match["clip_id"] != selected:
                continue
            if uri not in taken and clips[match["clip_id"]]["video_url"] not in taken and reserved.get(uri, i) == i:
                options.setdefault(uri, match)
        if selected and not options:
            raise ValueError(f"第 {i} 镜指定短片不可用，请核对时长、画幅和文件")
        if i in preferred:
            # Sort before reducing to the N best options for N shots.
            choices[i] = dict(sorted(options.items(), key=lambda pair: (
                -pair[1]["count"], pair[1]["clip_id"] != preferred[i])))
    probes, errors = {}, {}
    while True:
        # With N shots at most N-1 better choices can be occupied. Probe only
        # selected files, and never carry cached metadata into confirmation.
        top = {i: dict(islice(options.items(), len(choices))) for i, options in choices.items()}
        assigned = _allocate(top, preferred)
        result = []
        seen = set(taken)
        for i, uri in sorted(assigned.items(), key=lambda pair: pair[1] not in reserved):
            match = choices[i][uri]
            offset = overrides[i].offset if i in overrides else request.offset
            try:
                row, view = _prepare(root, state, i, match["clip_id"], probes, request.target, issues, offset)
                if row["sha256"] in seen:
                    raise ValueError("原片内容已用于其他镜头，请选择不同的短片")
                seen.add(row["sha256"])
            except (ValueError, OSError) as exc:
                errors[i] = "无法读取候选文件" if isinstance(exc, OSError) else str(exc)
                if uri in reserved:
                    raise ValueError(f"第 {i} 镜指定短片不可用。{errors[i]}") from exc
                del choices[i][uri]
                continue
            result.append(dict(**view, reason=match["reason"], matched=match["count"]))
        if len(result) == len(assigned):
            break
    for i in choices.keys() - assigned.keys():
        skipped[i] = errors.get(i, "没有可用的不同短片，请核对画幅、时长和素材文件")
    return dict(revision=state["revision"], target=request.target, items=sorted(result, key=lambda r: r["scene_index"]),
                request={**request.model_dump(exclude={"preferred"}), "scene_indexes": ids}, adjustable=list(choices),
                skipped=[dict(scene_index=i, reason=skipped[i]) for i in sorted(skipped)], images=0, videos=0)


def verify_batch(root, state, request):
    """Re-probe the selected subset before changing any versions."""
    ids = [item.scene_index for item in request.items]
    issues = _issues(root, state)
    if len(set(ids)) != len(ids) or _eligibility(root, state, ids, request.target, issues):
        raise Conflict("目标镜头重复或已有受保护的片段，请重新匹配")
    sources = used_sources(root, state)
    rows, changes = [], []
    probes = {}
    for item in request.items:
        row, view = _prepare(root, state, item.scene_index, item.clip_id, probes, request.target, issues, item.offset)
        if view["receipt"] != item.receipt or row["video_url"] in sources or row["sha256"] in sources:
            raise Conflict("候选文件重复或内容发生变化，请重新匹配")
        sources.update((row["video_url"], row["sha256"]))
        rows.append(row)
        changes.extend(view.get("edit_changes", []))
    return sorted(rows, key=lambda r: r["scene_index"]), changes
