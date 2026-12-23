"""Check reuse of identical source intervals without judging visual content."""
from __future__ import annotations

import re
from collections import defaultdict

from agents.rough_cut import source_cuts
from services.project_media import clip_digest
from services.studio_edit import film_shots, review_covers, validate_edit
from services.studio_runtime import fingerprint


UNIT = 1_000_000  # Same time precision as the saved timeline.
SUBJECT = r"(?:重复(?:的)?(?:用片|画面|镜头|片段|原片)|原片(?:区间)?重叠)"
FIX = re.compile(rf"(?:请帮我|帮我|请)?(?:自动|一键)?(?:避开|错开|修复|调整){SUBJECT}")
CHECK = re.compile(rf"(?:请帮我|帮我|请)?(?:检查|查看|核对|查找|查一下|复核)(?:一下)?"
                   rf"(?:当前|全片|时间线|剪辑)?(?:有没有|是否有|的)?{SUBJECT}[。！？!?]?")


def _interval(cut):
    start = round(cut["clip_in"] * UNIT)
    return start, start + round(cut["duration"] * UNIT)


def _covered(spans):
    """A frame seen three times counts once per extra occurrence."""
    total = end = 0
    for left, right in sorted(spans):
        total += max(0, right - max(left, end))
        end = max(end, right)
    return total


def _scan(cuts, sources):
    previous = defaultdict(list)
    items, skipped, total = [], [], 0
    for n, cut in enumerate(cuts, 1):
        i = cut["scene_index"]
        digest = sources.get(i)
        if not digest:
            skipped.append(n)
            continue
        start, end = _interval(cut)
        overlaps = [(position, max(a, start), min(b, end)) for position, a, b in previous[digest]
                    if start < b and a < end]
        if overlaps:
            shared = _covered((a, b) for _, a, b in overlaps)
            items.append(dict(position=n, scene_index=i, earlier=[pos for pos, _, _ in overlaps],
                              clip_in=start / UNIT, end=end / UNIT, seconds=shared / UNIT))
            total += shared
        previous[digest].append((n, start, end))
    return dict(total=len(cuts), checked=len(cuts) - len(skipped), skipped=skipped,
                items=items, seconds=total / UNIT)


def inspect(state, root, clips, local):
    """Skip placeholders, lost files and cuts still pinned to an older take."""
    edit = state.get("edit_decision") or {}
    cuts = edit.get("cuts") or [dict(scene_index=i, clip_in=clips.get(i, {}).get("clip_in", 0),
                                     duration=clips.get(i, {}).get("duration", 0)) for i in film_shots(state)]
    available = {cut["scene_index"] for cut in cuts} & set(local)
    stale = {c["scene_index"] for c in cuts if c.get("version_id") and
             c["version_id"] != clips.get(c["scene_index"], {}).get("version_id")}
    sources = {i: clip_digest(root, state["id"], clips[i]) for i in available - stale}
    return _scan(cuts, sources)


def describe(report):
    lines = [f"已核对 {report['checked']}/{report['total']} 段。仅比对相同原片的裁切区间，未检查画面相似度。"]
    if report["items"]:
        lines.append(f"重复用片共 {report['seconds']:g} 秒。")
        for item in report["items"][:8]:
            earlier = "、".join(map(str, item["earlier"]))
            lines.append(f"第 {item['position']} 段（镜 {item['scene_index']}）与第 {earlier} 段重叠 {item['seconds']:g} 秒。")
        lines.append("有意重复可以保留。也可以说“自动避开重复用片”，先预览入点调整。")
    elif report["checked"]:
        lines.append("已检查的片段没有重复用片。")
    if report["skipped"]:
        lines.append("第 " + "、".join(map(str, report["skipped"])) + " 段缺少可核对的原片或引用已变更。")
    return "\n".join(lines)


def _place(moving, gaps):
    """Prefer nearby edges, reconsidering a placement if it strands a later cut."""
    failed = set()

    def search(index, free):
        if index == len(moving):
            return []
        # Only capacity determines feasibility. Coordinates matter for preference.
        key = index, tuple(sorted(b - a for a, b in free))
        if key in failed:
            return None
        if len(failed) >= 12000:
            raise ValueError("重复用片的可选区间过多，请先手动调整部分入点，再预览其余片段。未修改剪辑")
        _, previous, length = moving[index]
        options = []
        for j, (a, b) in enumerate(free):
            if b - a >= length:
                # An edge leaves the largest contiguous space for later cuts.
                start = min((a, b - length), key=lambda x: (abs(previous - x), -x))
                options.append((abs(previous - start), -start, j))
        tried = set()
        for _, negative_start, j in sorted(options):
            a, b = free[j]
            if b - a in tried:
                continue
            tried.add(b - a)
            start = -negative_start
            rest = (a + length, b) if start == a else (a, b - length)
            next_free = free[:j] + free[j + 1:]
            if rest[1] > rest[0]:
                next_free.append(rest)
            if (tail := search(index + 1, next_free)) is not None:
                return [start, *tail]
        failed.add(key)
        return None

    return search(0, gaps)


def _separate(cuts, positions, limit):
    """Keep the first use and every disjoint range fixed. Fit longer repeats first."""
    fixed, moving = [], []
    for n in positions:
        start, end = _interval(cuts[n - 1])
        if any(start < b and a < end for a, b in fixed):
            moving.append((n, start, end - start))
        else:
            fixed.append((start, end))
    if not moving:
        return
    gaps, left = [], 0
    for right, after in [*sorted(fixed), (limit, limit)]:
        if left < right:
            gaps.append((left, right))
        left = after
    moving.sort(key=lambda item: -item[2])
    required = sum(length for _, _, length in moving)
    room = [b - a for a, b in gaps]
    starts = _place(moving, gaps) if required <= sum(room) else None
    if starts is None:
        repeats = "、".join(str(n) for n, _, _ in sorted(moving))
        raise ValueError(f"第 {repeats} 段共需 {required/UNIT:g} 秒，无法全部错开。"
                         f"保留其他用片后可用 {sum(room)/UNIT:g} 秒，最长空段 {max(room, default=0)/UNIT:g} 秒。"
                         "请手动调整入点、缩短片段或换片，未修改剪辑")
    for (n, previous, length), start in zip(moving, starts):
        cut = cuts[n - 1]
        cut["clip_in"] = start / UNIT
        yield dict(position=n, scene_index=cut["scene_index"], previous_in=previous / UNIT,
                   clip_in=start / UNIT, end=(start + length) / UNIT)


def propose(state, root, instruction="自动避开重复用片"):
    """Offer an all-or-nothing draft. Never change timing, voices, or selected takes."""
    decision, _ = source_cuts(state, root, True)
    clips = {c["scene_index"]: c for c in state["outputs"]["video_generation"]}
    files, sources, groups = {}, {}, defaultdict(list)
    for n, cut in enumerate(decision.cuts, 1):
        i = cut.scene_index
        row = clips[i]
        uri = row["video_url"]
        if uri not in files:
            files[uri] = clip_digest(root, state["id"], row, fresh=True)
        if not files[uri] or any(v and v != files[uri] for v in
                                 (row.get("sha256"), (row.get("review") or {}).get("sha256"))):
            raise ValueError(f"第 {i} 镜原片变化，请先补回原件或重新审片")
        sources[i] = files[uri]
        groups[files[uri]].append(n)
    cuts = decision.model_dump()["cuts"]
    before = _scan(cuts, sources)
    if not before["items"]:
        raise ValueError("当前剪辑没有发现重复用片，保留原有入点")
    changes = []
    for positions in groups.values():
        rows = [clips[cuts[n - 1]["scene_index"]] for n in positions]
        limit = round(min(r.get("source_duration") or r["duration"] for r in rows) * UNIT)
        changes.extend(_separate(cuts, positions, limit))
    if _scan(cuts, sources)["items"]:
        raise ValueError("调整后仍有重复用片，请手动核对剪辑区间")
    original = (state.get("edit_decision") or {}).get("cuts", [])
    review_again = sorted(i for i in sources if review_covers(clips[i], original) and not review_covers(clips[i], cuts))
    for cut, revised in zip(decision.cuts, cuts):
        cut.clip_in = revised["clip_in"]
    validate_edit(state, decision)
    receipt = "separate:" + fingerprint([state["id"], decision.model_dump(exclude={"instruction"}), sources])
    decision.instruction = instruction
    return dict(**decision.model_dump(), manifest=False, simulated=False,
                separation=dict(changes=sorted(changes, key=lambda c: c["position"]), seconds=before["seconds"],
                                review_again=review_again, receipt=receipt))
