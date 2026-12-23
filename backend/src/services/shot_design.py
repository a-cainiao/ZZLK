"""Resolve references and shot-specific frame requirements without calling a model."""
from __future__ import annotations

import re
from typing import Literal

from agents.shot_scope import scoped_memory
from services.asset_matching import (
    LEAD_TITLES, match_names, match_shot, material_text, preferred_assets, shot_context, title_keys,
    visible_name, visible_titles,
)
from services.studio_runtime import fingerprint

FrameMode = Literal["first_frame_only", "first_last_frame"]
Strategy = Literal["auto", "first_frame_only", "first_last_frame"]
MAX_SHOTS = 60
MAX_IMAGES_PER_RUN = MAX_SHOTS * 2  # A first and an optional last frame per shot.
FIRST = "first_frame_only"
PAIR = "first_last_frame"


def element_catalog(elements) -> list[dict]:
    """IDs remain stable for one extraction. Re-extraction invalidates its descendants."""
    rows = []
    for i, item in enumerate(elements, start=1):
        row = item if isinstance(item, dict) else item.model_dump()
        rows.append({"id": f"{row['type']}_{i}", "kind": row["type"], "name": row["name"],
                     "description": row.get("description", ""), "aliases": row.get("aliases", [])})
    return rows


_VISUAL = ("title", "scene", "description", "visual_action", "ai_visual_prompt", "first_frame_intent",
           "last_frame_intent", "motion_between_frames", "seedance_prompt")
_COMMON = {"组合", "场景", "主体", "背景", "画面", "特写", "人物", "镜头", "主角", "产品", "物体",
           "视角", "环境", "风格", "动作", "效果", "表面", "近景", "远景", "室内", "光线", "户外"}


def infer_elements(shot: dict, catalog: list[dict]) -> list[str]:
    """Conservative legacy fallback. Never match general production or dialogue text."""
    visual = " ".join(str(shot.get(k, "")) for k in _VISUAL).casefold()
    visual = material_text(visual)
    titles = set(visible_titles(visual))
    ids = []
    for e in catalog:
        name = e["name"].strip().casefold()
        if not name:
            continue
        terms = [n for n in match_names(e) if n == name or len(n) > 1]
        if e["kind"] == "role":
            hit = any((bool(title_keys(term) & titles) if re.fullmatch(LEAD_TITLES, term) else visible_name(term, visual))
                      for term in terms)
        else:
            hit = any(term in visual for term in terms)
        if not hit and e["kind"] == "object":
            # Multi-part prop names are often shortened. People and locations
            # must not inherit identity merely from a shared pair of characters.
            words = re.findall(r"[\u4e00-\u9fff]+|[a-z0-9]{3,}", name)
            parts = {w[i:i + 2] for w in words if not w.isascii() for i in range(len(w) - 1)}
            anchors = (parts | {w for w in words if len(w) > 2}) - _COMMON
            hit = any(part in visual for part in anchors)
        if hit:
            ids.append(e["id"])
    return ids


def chosen_elements(shot: dict, catalog: list[dict]) -> list[str]:
    explicit = shot.get("element_ids")
    if explicit is None:
        return infer_elements(shot, catalog)
    allowed = {item["id"] for item in catalog}
    if set(explicit) - allowed:
        raise ValueError("第 %s 镜引用了本次要素清单中不存在的编号" % shot["scene_index"])
    return list(dict.fromkeys(explicit))


def assignment(shot, catalog, cards, count, preferred=()):
    """The preview and the binding tool must use exactly the same shot selection."""
    ids = chosen_elements(shot, catalog)
    return match_shot([e for e in catalog if e["id"] in ids], cards, shot["scene_index"], count, preferred,
                      shot_text=shot_context(shot))


def resolve_assets(shot, catalog, cards, count, *, strict=False, preferred=()):
    assets, problems = assignment(shot, catalog, cards, count, preferred)
    if strict and problems:
        raise ValueError(f"第 {shot['scene_index']} 镜" + "，".join(problems))
    return assets


def assignments(state: dict, cards: list[dict]) -> dict:
    catalog = element_catalog(state["outputs"].get("key_elements", []))
    preferred = preferred_assets(state["outputs"])
    return {s["scene_index"]: assignment(s, catalog, cards, state["settings"]["scene_count"], preferred)
            for s in state["outputs"].get("storyboard", [])
            if s["scene_index"] in state["valid"].get("storyboard", [])}


def changed_assignments(state: dict, previous: list[dict]) -> list[int]:
    before = assignments(state, previous)
    after = assignments(state, state["assets"])
    return sorted(i for i in after if before[i] != after[i])


def verify_bindings(rows: list[dict], state: dict) -> None:
    planned = assignments(state, state["assets"])
    for row in rows:
        i = row["scene_index"]
        if i not in planned:
            continue
        assets, problems = planned[i]
        if problems:
            raise ValueError(f"第 {i} 镜" + "，".join(problems))
        mandatory = [a for a in assets if re.fullmatch("[a-f0-9]{32}", a["id"])]
        assigned = row["assets"]
        if len({a["id"] for a in assigned}) != len(assigned):
            raise ValueError("请移除重复绑定的素材")
        for item in mandatory:
            actual = next((a for a in assigned if a["id"] == item["id"]), None)
            # Older snapshots do not have element IDs. Keep their version and references intact.
            if not actual or {**item, "element_ids": actual["element_ids"]} != actual:
                raise ValueError("请通过素材库更改已锁定的角色或基准图")
        if any(a["id"] not in {m["id"] for m in mandatory} and
               (a["references"] or a["character_id"] or re.fullmatch("[a-f0-9]{32}", a["id"])) for a in assigned):
            raise ValueError("角色和基准图须先在本项目素材库中锁定")


def _asset_summary(assets):
    inputs = _reference_inputs(assets)
    return {"asset_names": [a["name"] for a in assets],
            "reference_count": len(inputs), "reference_inputs": inputs,
            "text_only": [a["name"] for a in assets if not a.get("references")]}


def binding_preview(state: dict, scopes: dict, errors: list[str]) -> list[dict]:
    """Only describe inputs that will still exist once upstream tasks finish."""
    if "asset_binding" not in scopes or "key_elements" in scopes:
        return []
    rows = []
    for i, (assets, problems) in assignments(state, state["assets"]).items():
        if i not in scopes["asset_binding"] or i in scopes.get("storyboard", []):
            continue
        errors.extend(f"第 {i} 镜{problem}" for problem in problems)
        rows.append({"scene_index": i, "binding_state": "planned", **_asset_summary(assets)})
    return rows


def _reference_inputs(assets):
    """Preserve the image order and every identity attached to the same input."""
    references = {}
    for asset in assets:
        for ref in asset.get("references", []):
            look = " · " + asset["look"] if asset.get("look") else ""
            label = f"{asset['name']} v{asset.get('version', 1)} · {ref.get('view') or '基准图'}{look}"
            references.setdefault(ref["key"], []).append(label)
    return [{"key": key, "labels": labels} for key, labels in references.items()]


def _review_names(shot, catalog, assets):
    """Flag unbound names for human review, without overriding an intentional omission."""
    names = {(a.get("kind"), a["name"]) for a in assets}
    explicit = set(shot.get("element_ids") or [])
    visual = " ".join(str(shot.get(k, "")) for k in _VISUAL).casefold()
    linked = {eid for a in assets for eid in a.get("element_ids", [])}
    return [e["name"] for e in catalog if e["id"] not in linked and (e["kind"], e["name"]) not in names and
            (e["id"] in explicit or (len(e["name"].strip()) >= 2 and
             (visible_name(e["name"].casefold(), visual) if e["kind"] == "role" else e["name"].casefold() in visual)))]


def _review_assets(state, catalog, scopes):
    """Use current bindings across the film, resolving only missing or scheduled ones."""
    valid = state["valid"]
    current = set(valid.get("asset_binding", [])) - set(scopes.get("asset_binding", []))
    bound = {b["scene_index"]: b["assets"] for b in state["outputs"].get("asset_binding", [])
             if b["scene_index"] in current}
    result = {}
    for shot in state["outputs"].get("storyboard", []):
        i = shot["scene_index"]
        if i in valid.get("storyboard", []) and i not in scopes.get("storyboard", []):
            result[i] = bound[i] if i in bound else resolve_assets(
                shot, catalog, state.get("assets", []), state["settings"]["scene_count"],
                preferred=preferred_assets(state["outputs"]))
    return result


def _continuity_gaps(state, assets_by_shot, scopes, decisions):
    """Check shared image inputs per subject. This does not inspect image content."""
    current = set(state["valid"].get("generate_ref_images", [])) - set(scopes.get("generate_ref_images", []))
    frames = {r["scene_index"]: r for r in state["outputs"].get("generate_ref_images", [])
              if r["scene_index"] in current}
    subjects = {}
    sources = {}
    for i, assets in assets_by_shot.items():
        # An existing frame carries its own binding snapshot. Imported images have none.
        frame = frames.get(i, {})
        inputs = frame.get("bindings", []) if frame else assets
        urls = (frame.get("first_frame_url"), frame.get("last_frame_url"), decisions.get(i, {}).get("reuse_first_url"))
        sources[i] = {url.removeprefix("studio-reference://") for url in urls
                      if url and url.startswith("studio-reference://")}
        for a in assets:
            if a.get("kind") in ("role", "object"):
                subjects.setdefault((a["kind"], a["name"]), {})[i] = set()
        for a in inputs:
            group = subjects.get((a.get("kind"), a["name"]), {})
            if i in group:
                group[i].update(r["key"] for r in a.get("references", []))

    gaps = {}
    for (_, name), group in subjects.items():
        if len(group) < 2:
            continue
        users = {}
        for i, keys in group.items():
            for key in keys:
                users.setdefault(key, set()).add(i)
        # The source shot does not need to bind its own image back to itself.
        for i in group:
            for key in sources[i].intersection(users):
                users[key].add(i)
        covered = {i for ids in users.values() if len(ids) > 1 for i in ids}
        for i in group:
            if i not in covered and name not in gaps.setdefault(i, []):
                gaps[i].append(name)
    return gaps


def coverage_warnings(state) -> list[str]:
    """Report gaps for review. An unassigned element never implies a billable image."""
    valid = state["valid"].get("storyboard", [])
    if not valid:
        return []
    catalog = element_catalog(state["outputs"].get("key_elements", []))
    count = state["settings"]["scene_count"]
    warnings, used = [], set()
    bound = _review_assets(state, catalog, {})
    groups = {}
    for i, names in _continuity_gaps(state, bound, {}, {}).items():
        groups.setdefault(tuple(names), []).append(i)
    for names, ids in groups.items():
        warnings.append("第 " + "、".join(map(str, sorted(ids))) + " 镜的" + "、".join(names)[:300] +
                        "未与其他镜头共用基准图，可在「镜头素材」选择「设为跨镜基准」")
    for shot in state["outputs"].get("storyboard", []):
        i = shot["scene_index"]
        if i not in valid:
            continue
        assets = bound[i]
        names = {(a.get("kind"), a["name"]) for a in assets}
        used.update(names)
        linked = {eid for a in assets for eid in a.get("element_ids", [])}
        used.update((e["kind"], e["name"]) for e in catalog if e["id"] in linked)
        if not names:
            warnings.append(f"第 {i} 镜未关联要素或锁定素材，生图将只使用画面文字")
        elif missing := _review_names(shot, catalog, assets):
            warnings.append(f"第 {i} 镜提到但未绑定" + "、".join(missing)[:300] + "，请核对是否入画")
    if len(valid) == count:
        unused = [e["name"] for e in catalog if (e["kind"], e["name"]) not in used]
        if unused:
            warnings.append("分镜未使用的要素有" + "、".join(unused)[:300] + "，可在分镜与时间线核对")
    return warnings


def recommend(shot: dict | None) -> tuple[str, str]:
    if not shot:
        return FIRST, "分镜待生成，本次预先限定为首帧"
    hint = shot.get("frame_recommendation")
    reason = (shot.get("frame_reason") or "").strip()
    if hint in (FIRST, PAIR) and reason:
        return hint, reason[:160]
    start = shot.get("first_frame_intent", "")
    end = shot.get("last_frame_intent", "")
    motion = shot.get("motion_between_frames") or shot.get("visual_action") or ""
    if start and end and start != end:
        if re.search(r"定格|停在指定|准确落位|首尾呼应|无缝衔接|匹配剪辑|回到开场|对齐下一镜", end + motion):
            return PAIR, "结尾有明确的构图或衔接要求"
        if re.search(r"完全(?:打开|合上|闭合|展开|舒展|消失|绽放|融化|变成)|从无到有|由.+?变[为成]|"
                     r"从.+?(?:变[成为]|变到)|已(?:经)?(?:盛满|装满|注满|装好|关闭|打开|展开|点亮)|"
                     r"注入.{0,6}(?:大半|一半)|完全吸水舒展|从空杯到满杯|逐渐(?:展开|绽放|舒展变)", end + motion):
            return PAIR, "主体起止状态变化明显，需要控制终点"
    return FIRST, "常规动作或运镜，首帧即可确定构图"


def frame_decision(settings: dict, index: int, shot: dict | None = None):
    recommendation, why = recommend(shot)
    overrides = settings.get("frame_overrides", {})
    override = overrides.get(index, overrides.get(str(index)))
    mode = override or settings.get("frame_mode", "auto")
    if mode == "auto":
        mode, reason = recommendation, why
    else:
        reason = "单镜指定" if override else "项目统一指定"
    return dict(scene_index=index, mode=mode, count=2 if mode == PAIR else 1,
                reason=reason, recommended=recommendation, advice=why)


def shot_design(state: dict) -> list[dict]:
    catalog = element_catalog(state["outputs"].get("key_elements", []))
    predicted = assignments(state, state.get("assets", []))
    result = []
    for shot in state["outputs"].get("storyboard", []):
        i = shot["scene_index"]
        if i not in state["valid"].get("storyboard", []):
            continue
        assets, problems = predicted[i]
        result.append({**frame_decision(state["settings"], i, shot), **_asset_summary(assets),
                       "asset_ids": [a["id"] for a in assets if re.fullmatch("[a-f0-9]{32}", a["id"])],
                       "binding_issues": problems,
                       "elements": chosen_elements(shot, catalog),
                       "suggested": infer_elements(shot, catalog)})
    return result


def media_input_context(state, step, index):
    """Pin the actual shot at dispatch, after any planned writing and binding.

    Unrelated edits must not strand a paid result. A new take, new frame,
    scope-specific direction or changed visual inputs must never be overwritten.
    """
    image = step == "generate_ref_images"
    dependency = "asset_binding" if image else "generate_ref_images"
    if any(index not in state["valid"].get(k, []) for k in ("storyboard", dependency)):
        return None

    def row(key):
        return next((r for r in state["outputs"].get(key, []) if r["scene_index"] == index), None)

    shot, upstream = row("storyboard"), row(dependency)
    if not shot or not upstream:
        return None
    settings = state["settings"]
    mode = frame_decision(settings, index, shot)["mode"]
    if image:
        # These three fields are post-production edits for reference images.
        # Video prompts, in contrast, can include all three.
        shot = {k: v for k, v in shot.items() if k not in {"caption", "dialogue_or_voiceover", "sfx"}}
    notes = scoped_memory(state.get("memory", []), state.get("memory_context", {}), [index])
    return fingerprint([step, settings["ratio"], mode, None if image else settings["audio_mode"],
                        shot, upstream, notes, row(step), row("video_generation") if image else None])


def first_frame_context(state, index):
    """A partial result can only stand in for the first half of a pair."""
    shot = next((r for r in state["outputs"].get("storyboard", []) if r["scene_index"] == index), None)
    if not shot:
        return None
    if frame_decision(state["settings"], index, shot)["mode"] != PAIR:
        return None
    return media_input_context(state, "generate_ref_images", index)


def planned_frames(plan, state, scopes: dict, available_first: set[int]) -> dict[int, dict]:
    """Freeze decisions at preview time. A regenerated storyboard cannot change the bill."""
    ids = set(scopes.get("generate_ref_images", [])) | set(scopes.get("video_generation", []))
    if not ids and not plan.configure_frames:
        return {}
    shots = {s["scene_index"]: s for s in state["outputs"].get("storyboard", [])}
    settings = plan.settings.model_dump()
    catalog = element_catalog(state["outputs"].get("key_elements", []))
    assets_by_shot = _review_assets(state, catalog, scopes)
    decisions = {}
    if plan.configure_frames:
        decisions = {i: frame_decision(settings, i, shot) for i, shot in shots.items()
                     if i in assets_by_shot and (not plan.scene_indexes or i in plan.scene_indexes)}
    bindings = {b["scene_index"] for b in state["outputs"].get("asset_binding", [])}
    existing = {r["scene_index"]: r for r in state["outputs"].get("generate_ref_images", [])}
    retained = (state.get("run") or {}).get("retained_candidates", {}) if plan.resume_id else {}
    for i in sorted(ids):
        shot = None if i in scopes.get("storyboard", []) else shots.get(i)
        decision = decisions[i] = frame_decision(settings, i, shot)
        if i not in scopes.get("generate_ref_images", []):
            # A video-only run should use the available first frame when auto
            # was capped at one before a storyboard existed, or on manual import.
            if (settings["frame_mode"] == "auto" and i not in settings["frame_overrides"]
                    and decision["mode"] == PAIR and existing.get(i, {}).get("first_frame_url")
                    and not existing[i].get("last_frame_url")):
                decision.update(mode=FIRST, count=1, reason="沿用已有首帧，不追加生图")
            continue
        saved = existing.get(i, {})
        first = saved.get("first_frame_url") or ""
        last = saved.get("last_frame_url") or ""
        # Never carry a stale first frame across new shot design or changed bindings.
        binding_ok = i not in scopes.get("asset_binding", []) or (plan.tail_only and saved.get("source") == "local")
        if candidate := retained.get(str(i)):
            if (not shot or not binding_ok or not candidate.get("context")
                    or candidate["context"] != first_frame_context(state, i)):
                raise ValueError(f"第 {i} 镜分镜、帧策略或绑定已变化，无法沿用取回的首帧，请重新规划")
            decision.update(reuse_first_url=candidate["url"], count=1, recovered_from=candidate["operation"],
                            reason="沿用已核对的中断任务首帧，仅补尾帧")
        elif (plan.reuse_valid and decision["mode"] == PAIR and shot and binding_ok and i in available_first
                and first.startswith(("studio-reference://", "mock://"))
                and (not plan.real_images or first.startswith("studio-reference://"))
                and (not last or (plan.real_images and not last.startswith("studio-reference://")))):
            decision.update(reuse_first_url=first, count=1, reason="沿用已有首帧，仅补尾帧")
        elif plan.tail_only:
            # Reject this request in preview instead of silently expanding to a pair.
            decision.update(count=0, reason="需要可复用的首帧")
        if not shot or i not in state["valid"].get("storyboard", []):
            decision["binding_state"] = "pending"
            continue
        if i in scopes.get("asset_binding", []):
            decision["binding_state"] = "planned"
        elif i in state["valid"].get("asset_binding", []) and i in bindings:
            decision["binding_state"] = "ready"
        else:
            decision["binding_state"] = "missing"
            continue
        assets = assets_by_shot[i]
        decision.update(_asset_summary(assets))
        decision["missing_elements"] = _review_names(shot, catalog, assets)
    gaps = _continuity_gaps(state, assets_by_shot, scopes, decisions)
    for i, decision in decisions.items():
        decision["continuity_gaps"] = gaps.get(i, [])
    return decisions
