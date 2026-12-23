"""Draft a non-destructive cut from explicit chat instructions, with no media calls."""
from __future__ import annotations

import re
from copy import deepcopy

from agents import footage_review, mix_planning, rough_cut
from agents.shot_scope import normalize, scene_indexes
from services.project_media import media_path
from services.studio_edit import EditDecision, film_shots, replacement_cuts, stale_references, updated_cuts, validate_edit
from services.studio_review import checksum, verify_clip_hash
from services.studio_runtime import fingerprint

_SHOT = r"(?:第|镜头?|分镜)?\d{1,3}(?:个)?(?:镜头?|分镜)?"
_ORDER = rf"(?P<order>{_SHOT}(?:(?:[、,，→]|->|然后|接着|再接|再|和){_SHOT})*)"
_REQUEST = re.compile(
    rf"^(?:请帮我|请|帮我)?(?:"
    rf"(?:剪辑顺序|镜头顺序|片段顺序)(?:改成|改为|为|是|[：:])?{_ORDER}"
    rf"|按(?:照)?(?P<sequence>{_SHOT}(?:(?:[、,，→]|->|然后|接着|再接|再|和){_SHOT})*)"
    rf"(?:的?顺序)?(?:来)?(?:剪辑|重排|拼接|剪成)"
    rf"|(?:只剪|仅剪|截取)(?P<single>第\d{{1,3}}(?:个)?(?:镜头?|分镜))"
    rf"|(?:把|将)第(?P<move>\d{{1,3}})(?:个)?(?:镜头?|分镜)(?:放到|放在|移到)(?P<where>开头|结尾|最前面?|最后面?)"
    rf")(?P<options>.*)$"
)
_SECONDS = r"(\d{1,4}(?:\.\d{1,3})?)秒"
_RELINK = re.compile(r"(?:请帮我|请|帮我)?(?:自动|一键)?(?:修复|同步|更新|重新关联)"
                     r"(?:所有|全部|失效的?)?(?:剪辑台?|时间线)(?:中|上)?的?(?:片段|原片|版本)?引用")


def relink(state, root, instruction="同步剪辑引用"):
    """Reconstruct the trim relative to the pinned take, even after multiple switches."""
    ids = stale_references(state)
    if not ids:
        raise ValueError("没有需要同步的剪辑引用。缺少有效片段时请先补片")
    edit, out = state["edit_decision"], state["outputs"]
    current = {r["scene_index"]: r for r in out["video_generation"]
               if r["scene_index"] in state["valid"]["video_generation"]}
    history = {(r["scene_index"], r.get("version_id")): r for r in state.get("video_versions", [])}
    failed = {r["scene_index"] for r in out.get("quality_check", [])
              if r["scene_index"] in state["valid"].get("quality_check", []) and r.get("file_status") == "failed"}
    changes, files = [], {}
    for i in ids:
        row = current[i]
        if i not in state["valid"].get("storyboard", []) or not row.get("version_id"):
            raise ValueError(f"第 {i} 镜缺少有效分镜或片段版本，请先补齐")
        if i in failed or (row.get("review") or {}).get("verdict") == "rejected":
            raise ValueError(f"第 {i} 镜当前版本已退回或文件检查失败，请先换片或复检")
        pinned = next(c["version_id"] for c in edit["cuts"] if c["scene_index"] == i)
        previous = history.get((i, pinned))
        if not previous:
            raise ValueError(f"第 {i} 镜缺少剪辑所用的旧版记录，无法推算入点。请在剪辑台手动确认")
        result = replacement_cuts(state, previous, row)
        if error := result.get("edit_issue"):
            raise ValueError(f"第 {i} 镜 · {error}，请手动调整。当前剪辑未改变")
        uri = row["video_url"]
        if not uri.startswith("mock://"):
            if uri not in files:
                files[uri] = checksum(media_path(root, state["id"], uri.removeprefix("studio-clip://")))
            verify_clip_hash(row, files[uri])
        changes.extend(dict(change, scene_index=i, previous_version=previous.get("version_number", 1),
                            version=row.get("version_number", 1)) for change in result["edit_changes"])
    cuts = updated_cuts(state, [current[i] for i in ids], changes)
    draft = EditDecision(revision=state["revision"], cuts=cuts, mix=edit.get("mix"), instruction=instruction)
    validate_edit(state, draft)
    receipt = fingerprint([state["id"], edit["id"], draft.model_dump(exclude={"instruction"}), files])
    return dict(**draft.model_dump(), relinks=sorted(changes, key=lambda r: r["position"]),
                relink_receipt=receipt, manifest=False,
                simulated=any(current[c.scene_index]["video_url"].startswith("mock://") for c in draft.cuts))


def rehearsal(message, state, selected):
    """Open the editor's read-only player. A set of shots never changes the cut order."""
    text = normalize(message).rstrip("。！!")
    match = re.fullmatch(
        r"(?:请帮我|帮我|请)?(?:先|只|仅)?(?:预演|试看|连播)(?:一下)?(?:当前|现有|已保存的?)?"
        r"(?P<scope>全片|整片|时间线|剪辑|分镜|全部镜头|(?:选中|所选)的?(?:镜头|分镜)|"
        r"第\d{1,3}(?:(?:、|,|，|和|到|至|-|~)第?\d{1,3})*个?(?:镜头?|分镜))"
        r"(?:的(?:剪辑|时间线|分镜))?", text)
    if not match:
        return None
    chosen = match["scope"]
    ids = scene_indexes(chosen)
    if chosen.startswith(("选中", "所选")):
        if not selected:
            raise ValueError("请先在画布选择要预演的镜头")
        ids = sorted(set(selected))
    available = set(film_shots(state))
    if not available <= set(state["valid"].get("storyboard", [])):
        raise ValueError("请先完成当前剪辑所需的分镜设计")
    if missing := sorted(set(ids) - available):
        raise ValueError("第 " + "、".join(map(str, missing)) + " 镜不在当前时间线中，未扩大预演范围")
    return {"revision": state["revision"], "scene_indexes": ids}


def propose_edit(message: str, state: dict, root=None) -> dict | None:
    """Keep repeated shots in order. A normal shot selection is a set and cannot express an edit."""
    text = normalize(message).rstrip("。！!")
    if _RELINK.fullmatch(text):
        return relink(state, root, message)
    if footage_review.FIX.fullmatch(text):
        return footage_review.propose(state, root, message)
    if proposal := rough_cut.from_message(text, message, state, root):
        return proposal
    match = _REQUEST.fullmatch(text)
    mixing = mix_planning.requested(text)
    if not (match or mixing) or re.search(r"[?？]|如何|怎么|可以吗|能否|只讨论|只分析", text):
        return None
    valid = set(state["valid"].get("video_generation", []))
    clips = {r["scene_index"]: r for r in state["outputs"].get("video_generation", [])
             if r["scene_index"] in valid and r.get("version_id")}
    previous = state.get("edit_decision") or {}

    def original(i):
        row = clips.get(i)
        if not row:
            raise ValueError(f"第 {i} 镜还没有可用版本，请先导入原片或采用候选短片。未启动生成")
        return dict(scene_index=i, version_id=row["version_id"], clip_in=row.get("clip_in", 0),
                    duration=row["duration"], transition="cut", muted=False)

    if mixing:
        cuts = deepcopy(previous.get("cuts")) or [original(i) for i in film_shots(state)]
        mix, changes = mix_planning.apply(text, state["settings"], cuts, previous.get("mix"))
        decision = EditDecision(revision=state["revision"], cuts=cuts, mix=mix, instruction=message)
        validate_edit(state, decision)
        return dict(**decision.model_dump(), manifest=False, mix_changes=changes,
                    simulated=any(clips[c.scene_index]["video_url"].startswith("mock://") for c in decision.cuts))
    if match["move"]:
        i = int(match["move"])
        original(i)
        cuts = deepcopy(previous.get("cuts")) or [original(n) for n in film_shots(state)]
        positions = [n for n, cut in enumerate(cuts) if cut["scene_index"] == i]
        if len(positions) != 1:
            raise ValueError(f"当前剪辑中第 {i} 镜出现 {len(positions)} 次，请在剪辑台选择需要移动的片段")
        moved = cuts.pop(positions[0])
        cuts.insert(0 if match["where"] in {"开头", "最前", "最前面"} else len(cuts), moved)
    else:
        numbers = re.findall(r"\d+", match["order"] or match["sequence"] or match["single"])
        if len(numbers) > 60:
            raise ValueError("每份剪辑最多可以引用 60 段")
        cuts = [original(int(n)) for n in numbers]

    options = match["options"].strip("，,、。；;")
    manifest = False
    for clause in filter(None, re.split(r"[、,，。；;]", options)):
        offset = re.fullmatch(r"(?:每段|每镜)?(?:从|入点)(?:第)?" + _SECONDS
                              + r"(?:开始|起)?(?:取" + _SECONDS + ")?", clause)
        length = re.fullmatch(r"(?:每段|每镜|各|均)?(?:保留|截取|取|时长|剪成|剪为)?(?:前)?" + _SECONDS, clause)
        if offset:
            for cut in cuts:
                cut["clip_in"] = float(offset[1])
                if offset[2]:
                    cut["duration"] = float(offset[2])
        elif length:
            for cut in cuts:
                cut["duration"] = float(length[1])
        elif clause in {"淡入淡出", "直切", "静音原声", "去掉原声", "保留原声"}:
            for cut in cuts:
                if clause in {"淡入淡出", "直切"}:
                    cut["transition"] = "fade" if clause == "淡入淡出" else "cut"
                else:
                    cut["muted"] = clause != "保留原声"
        elif re.fullmatch(r"(?:先|只|然后)?(?:给我)?(?:预览|看|生成|出)?剪辑清单", clause):
            manifest = True
        elif not re.fullmatch(r"(?:禁止|不|不要|无需|暂不)(?:重新)?(?:生成视频|生成图片|重拍|补拍|出图|导出MP4)", clause, re.I):
            raise ValueError(f"无法确认“{clause[:48]}”的剪辑方式。请指定镜头顺序、入点、时长或转场，当前剪辑未改动")

    decision = EditDecision(revision=state["revision"], cuts=cuts, mix=previous.get("mix"), instruction=message)
    validate_edit(state, decision)
    return dict(**decision.model_dump(), manifest=manifest,
                simulated=any(clips[c.scene_index]["video_url"].startswith("mock://") for c in decision.cuts))
