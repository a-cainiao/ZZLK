"""Local video controls. A proposal can change one run, never the permission to spend."""
from __future__ import annotations

import re
from decimal import Decimal

from agents.creative_intent import creative_instruction
from agents.shot_scope import scene_indexes
from services.seedance import FAST, MINI, MODELS, PIXELS, STANDARD, VideoDefaults, resolutions
from services.video_cost import budget_issue, cost_fen, effective_budget, estimated_tokens, quote, shot_quote

_TIER = re.compile(r"mini|最便宜|最低成本|经济试镜|fast|快速版|日常制作|标准版|精品制作|seedance[-.]?2[.-]0", re.I)
_SIZE = re.compile(r"(?<!\d)(480p|720p|1080p|4k)(?![a-z\d])", re.I)
_COST = re.compile(r"多少钱|多少元|多贵|花费多少|要花多少|价格|计费|报价|核价|估价|预算多少|(?:算|估|查|看|多少|什么).{0,16}(?:费用|成本|开销|预算)|(?:费用|成本|预算).{0,5}(?:多少|怎样|如何|够吗|[?？])")
_BUDGET = re.compile(
    r"(?:预算|最多花|限额)[^\d，。；]{0,8}(\d+(?:\.\d+)?)(?![\d.秒镜张段分])"
    r"|(?:控制在|不超过|上限|不高于|不超)[^\d，。；]{0,6}(\d+(?:\.\d+)?)元"
)
_SKIP = re.compile(r"只补|跳过已有|跳过已完成|缺失|缺少|未完成|没生成|已有.{0,6}不|已.{0,4}(?:完成|生成).{0,8}(?:跳过|不|别)")
_TAKE = re.compile(r"生成|制作|试镜|测试|换成?|重做|重跑|预览|试一下|试试|只补|视频片段|出片|渲染|调到|调整|改成|改为|[升降](?:级)?[到为至]|做视频|用.+做|(?:镜头?|全片|视频|全部|统一)(?:使?用|设为|选)")
_OTHER = re.compile(r"全流程|完整流程|全部流程|做到|跑到|运行到|执行到|先写|剧本|大纲|生成图片|生成参考帧|生成首帧|生成分镜|设计分镜|分镜设计|脚本|生图|配音|导出|剪辑|合成|自动完成")
_GROUP = re.compile(r"[，,。；;](?=(?:再|然后|只|仅)?(?:将|把|给)?(?:第|镜头|分镜|镜号|#|其余|剩下|其他|全片|全流程))")


def resolution_in(text: str) -> str | None:
    match = _SIZE.search(text)
    return match[1].lower() if match else None


def requests_spec(text: str) -> bool:
    return bool(_TIER.search(text) or _SIZE.search(text))


def budget_in(text: str) -> int | None:
    """A user-specified price ceiling applies only to the current proposal."""
    budgets = []
    for match in _BUDGET.finditer(re.sub(r"\s+", "", text)):
        amount = Decimal(match[1] or match[2]) * 100
        if not 1 <= amount <= 100_000_000 or amount != int(amount):
            raise ValueError("请用人民币指定 0.01 至 1000000 元的预算，最多两位小数。")
        budgets.append(int(amount))
    return min(budgets, default=None)


def project_defaults(context: dict, index: int | None = None) -> VideoDefaults:
    defaults = context.get("_video_defaults", VideoDefaults())
    overrides = context.get("video_overrides", {})
    # Settings may be freshly validated (integer keys) or restored from JSON.
    cfg = overrides.get(index) or overrides.get(str(index)) or context.get("video_config")
    if not cfg:
        return defaults
    return VideoDefaults(cfg["model"] or defaults.model, cfg["resolution"], defaults.budget_fen)


def _models(text: str) -> list[str]:
    result = []
    if re.search(r"mini|最便宜|最低成本|经济试镜", text, re.I):
        result.append(MINI)
    if re.search(r"fast|快速版|日常制作", text, re.I):
        result.append(FAST)
    if re.search(r"标准版|精品制作|seedance[-.]?2[.-]0(?!-?(?:mini|fast)|系列)", text, re.I):
        result.append(STANDARD)
    return result


def choice(text: str, defaults: VideoDefaults) -> dict | None:
    models = _models(re.sub(r"\s+", "", text))
    if len(models) > 1 or len({s.lower() for s in _SIZE.findall(text)}) > 1:
        raise ValueError("同一镜头出现多种规格，请按镜头分开指定，例如「第1镜用 Mini 480p，第2镜用 Fast 720p」。")
    model, size = next(iter(models), None), resolution_in(text)
    if not model and not size:
        return None
    if not size:
        size = MODELS[model][2] if model else defaults.resolution
        if model == STANDARD and "精品制作" not in text:
            size = "720p"
    if not model:
        model = STANDARD if size in ("1080p", "4k") else defaults.model
    if size not in resolutions(model):
        raise ValueError(f"{MODELS[model][0]} 仅支持 480p 和 720p。需要更高清晰度请明确选标准版。")
    return {"model": model if model in MODELS else "", "resolution": size}


def choices(text: str, context: dict, selected: list[int]) -> tuple[dict | None, dict, list[int]]:
    """Keep distinct shot specifications separate from an optional whole-film default."""
    defaults = project_defaults(context)
    groups = [(scene_indexes(c), c) for c in _GROUP.split(text) if requests_spec(c)]
    if len(groups) < 2:
        spec = choice(text, defaults)
        if spec and not _models(text) and context.get("video_overrides"):
            # A resolution-only change must not replace individual model choices.
            ids = selected or [s["scene_index"] for s in context.get("storyboard", [])]
            by_shot = {i: choice(text, project_defaults(context, i)) for i in ids}
            if by_shot and all(s == by_shot[ids[0]] for s in by_shot.values()):
                return by_shot[ids[0]], {}, selected
            return spec, {i: s for i, s in by_shot.items() if s != spec}, selected
        return spec, {}, selected
    uniform, overrides, all_shots = None, {}, False
    for ids, clause in sorted(groups, key=lambda pair: bool(pair[0])):
        if not ids:
            spec = choice(clause, defaults)
            if uniform and uniform != spec:
                raise ValueError("请为每种视频规格指定镜头范围。")
            uniform = spec
            all_shots |= bool(re.search("全片|其余|其他|剩下|全流程|完整流程|全部流程", clause))
            continue
        for i in ids:
            base = VideoDefaults(uniform["model"] or defaults.model, uniform["resolution"]) if uniform else project_defaults(context, i)
            spec = choice(clause, base)
            if i in overrides and overrides[i] != spec:
                raise ValueError(f"第 {i} 镜的规格有冲突，请为它指定一组模型和清晰度。")
            overrides[i] = spec
    if not uniform and set(selected) - overrides.keys():
        raise ValueError("有镜头未指定规格，请按镜头分别写明模型和清晰度。")
    return uniform, overrides, [] if all_shots else selected


def _scoped_quote(text: str, context: dict, selected: list[int], ratio: str) -> str:
    """Quote a concrete combination using the same shot lengths and rounding as a preview."""
    uniform, overrides, selected = choices(text, context, selected)
    shots = {s["scene_index"]: s["duration"] for s in context["storyboard"]}
    if (set(selected) | overrides.keys()) - shots.keys():
        return "没有找到所选镜头的完整时长，请核对镜号。"
    groups = {}
    seconds = requested = total = 0
    for i in selected or sorted(shots):
        default = project_defaults(context, i)
        spec = overrides.get(i) or uniform or {}
        model = spec.get("model") or default.model
        size = spec.get("resolution") or default.resolution
        item = shot_quote(model, size, ratio, shots[i], pad_short=True)
        if model not in MODELS:
            return f"第 {i} 镜使用自定义模型，无法可靠估计总价。请选择内置模型后核价。"
        if item["estimated_fen"] is None:
            return f"第 {i} 镜无法核价。请检查清晰度并将超过 15 秒的长镜拆分后重试。"
        ids, amount = groups.get((model, size), ([], 0))
        ids.append(i)
        groups[model, size] = (ids, amount + item["estimated_fen"])
        seconds += shots[i]
        requested += item["request_duration"]
        total += item["estimated_fen"]
    lines = [f"按 {ratio}、共 {seconds} 秒、无参考视频估算，合计约 ¥{total / 100:.2f}。"]
    if requested > seconds:
        lines.append(f"短镜按最低 4 秒计费，共生成 {requested} 秒。需在预览勾选短镜裁剪。")
    for (model, size), (ids, amount) in groups.items():
        label = "4K" if size == "4k" else size
        lines.append(f"第 {'、'.join(map(str, ids))} 镜 · {MODELS[model][0]} {label} 约 ¥{amount / 100:.2f}")
    budget = effective_budget(project_defaults(context), budget_in(text))
    if issue := budget_issue(total, budget):
        lines.append(issue)
    lines.append("按所列镜头全部重做估算，未执行生成。实际以方舟账单为准。")
    return "\n".join(lines)


def _comparison_pairs(text: str) -> set[tuple[str, str]]:
    """Keep 'Mini 480p vs Fast 720p' distinct from 'Mini and Fast, both 720p'."""
    pairs = set()
    for part in re.split(r"[，,、；;]|对比|和|或|与|vs\.?", text, flags=re.I):
        targets = _models(part)
        sizes = {s.lower() for s in _SIZE.findall(part)}
        if not targets and not sizes:
            continue
        if len(targets) != 1 or len(sizes) != 1:
            return set()
        pairs.add((targets[0], sizes.pop()))
    return pairs


def _cost_report(text: str, context: dict, selected: list[int]) -> str:
    ratio = next((r for r in PIXELS if r in text.replace("：", ":")), context.get("ratio", "9:16"))
    shots = context.get("storyboard") or []
    length = re.search(r"(\d{1,4})(分钟|秒)", text)
    targets = _models(text)
    requested = {size.lower() for size in _SIZE.findall(text)}
    by_shot = sum(requests_spec(c) for c in _GROUP.split(text)) > 1 and bool(scene_indexes(text))
    configured = not requests_spec(text) or re.search(r"当前设置|现有规格|已选规格|按镜头设置", text)
    concrete = configured or len(targets) <= 1 and len(requested) == 1
    if shots and not length and (by_shot or (concrete and not re.search("对比|比较|分别|各款|各个|每种", text))):
        try:
            return _scoped_quote(text, context, selected, ratio)
        except ValueError as exc:
            return str(exc)
    durations = [s["duration"] for s in shots if not selected or s["scene_index"] in selected]
    note = ""
    if selected and (not shots or len(durations) != len(selected)):
        return "没有找到所选镜头的完整时长。请核对镜号，或提供要估算的视频总时长。"
    seconds = sum(durations) or context.get("duration_seconds", 15)
    if length:
        seconds = int(length[1]) * (60 if length[2] == "分钟" else 1)
    if seconds < 1:
        return "请输入大于 0 的视频时长。"
    if durations and seconds == sum(durations):
        if max(durations) > 15:
            return "当前分镜含超过 15 秒的镜头。Seedance 2.0 单段最多 15 秒，请先拆分长镜再核价。"
        parts = [max(4, s) for s in durations]
    else:
        # A standalone duration describes a whole film, potentially several clips.
        parts = [max(seconds, 4)]
    if sum(parts) > seconds:
        note = f"短镜按最低 4 秒计费，共生成 {sum(parts)} 秒。需在预览勾选短镜裁剪。\n"
    pairs = _comparison_pairs(text)
    lines = []
    for model, (label, _, _) in MODELS.items():
        if targets and model not in targets:
            continue
        prices = []
        for res in resolutions(model):
            if (requested and res not in requested) or (pairs and (model, res) not in pairs):
                continue
            # Match the preview, which displays and sums rounded per-shot amounts.
            fen = sum(cost_fen(model, res, estimated_tokens(res, ratio, part)) for part in parts)
            prices.append(f"{'4K' if res == '4k' else res} 约 ¥{fen / 100:.2f}")
        if prices:
            lines.append(label + " · " + "，".join(prices))
    if not lines:
        return "该模型不支持指定清晰度，请改用 480p、720p 或标准版。"
    return (f"按 {ratio}、共 {seconds} 秒、无参考视频估算，单段需 4 至 15 秒。\n" + note + "\n".join(lines)
            + "\n仅估算视频费用，未执行生成。实际以方舟账单为准。")


def report(text: str, context: dict, selected: list[int]) -> str | None:
    if not (selected or requests_spec(text) or re.search("视频|试镜|模型|短片|成片|短剧|分镜|镜头|全片|当前规格", text)):
        return None
    if re.search(r"每次真实视频上限|视频生成上限|每次.{0,5}视频.{0,5}上限|最多.{0,5}几段", text):
        limit = context.get("video_limit", 0)
        return f"每次真实视频上限为 {limit} 段，0 表示关闭。可在「设置 → 图片与视频」调整上限和预算。本次未修改设置。"
    if not selected and re.search(r"(选中|所选|当前|这些|这几)(的|这个|个)?(?:镜头|分镜|镜)", text):
        selected = context.get("selected_shots", [])
        if not selected and _COST.search(text):
            return "请先选择要估价的镜头，或在指令中写明镜号。"
    if _COST.search(text) or (requests_spec(text) and re.search(r"(?:仅|只)预览|只看报价|只核价", text)
                              and re.search(r"(?:不|不要|禁止|暂不)(?:生成|提交|执行|运行)", text)):
        return _cost_report(text, context, selected)
    return None


def _allocate(shots: list[dict], ratio: str, budget: int) -> dict:
    """Start with Mini. Upgrade priority shots first, never add extra clips."""
    def priority(s):
        subject = " ".join(str(s.get(k, "")) for k in ("shot_type", "title", "description", "shot_function"))
        return bool(re.search(r"特写|主角|人脸|人物|产品|商品|细节|展示|定格|高潮", subject))

    def cost(s, model, size):
        return quote(model, size, ratio, s["duration"])["estimated_fen"]

    choices = {s["scene_index"]: dict(model=MINI, resolution="480p") for s in shots}
    if not shots or any(not 4 <= s["duration"] <= 15 for s in shots):
        return choices
    left = budget - sum(cost(s, MINI, "480p") for s in shots)
    for model, size in [(MINI, "720p"), (FAST, "720p"), (STANDARD, "720p"), (STANDARD, "1080p")]:
        for shot in sorted(shots, key=priority, reverse=True):
            current = choices[shot["scene_index"]]
            delta = cost(shot, model, size) - cost(shot, current["model"], current["resolution"])
            if delta <= left:
                current.update(model=model, resolution=size)
                left -= delta
    return choices


def propose(text: str, positive: str, context: dict, plan: dict, selected: list[int], blocked: set[str]) -> dict | None:
    """Interpret explicit video instructions locally so cost checks never require a model."""
    defaults = project_defaults(context)
    requested = requests_spec(positive)
    amount = plan.get("video_budget_fen")
    if not (requested or amount or re.search("视频|试镜|模型|短片|成片", text)):
        return None
    if not (requested or amount or (_SKIP.search(text) and "视频" in positive)):
        return None
    if _OTHER.search(positive):
        return None
    if re.search("不执行|不要执行|不要运行|只规划|只讨论|不生成视频|不要生成视频|仅分析|禁止生成|[?？吗]$", text):
        return dict(plan, reply="本次未安排生成，也没有改动分镜。可指定模型、清晰度和镜号询问费用。")
    if re.search(r"(?:画面|运镜|字幕|台词|标题|时长)(?:改为|设置为|调整为|改成|换成)", positive):
        return None
    keep = bool(_SKIP.search(text))
    if not (_TAKE.search(positive) or amount or keep):
        return dict(plan, reply="可指定要生成的镜头，或在「视频片段」调整模型和清晰度。本次未执行。")
    if "video_generation" in blocked:
        return dict(plan, reply="视频生成已被限制，请明确允许生成视频后再预览。")
    if any(not 1 <= i <= plan["scene_count"] for i in selected):
        return dict(plan, reply="镜头编号超出范围，请核对分镜。")
    if not context.get("storyboard"):
        return dict(plan, reply="请先完成分镜设计，再按镜头预览视频费用。也可以直接询问指定时长的估价。")
    try:
        spec, custom, selected = choices(positive, context, selected)
    except ValueError as exc:
        return dict(plan, reply=str(exc))
    shots = [s for s in context["storyboard"] if not selected or s["scene_index"] in selected]
    allocate = amount is not None and not spec and not custom
    if allocate:
        limit = min(amount, defaults.budget_fen or amount)
        custom = _allocate(shots, context.get("ratio", "9:16"), limit)
    scope = "第 " + "、".join(map(str, selected)) + " 镜" if selected else "全片"
    label = "按预算优先提高特写、人物与产品展示镜头的规格" if allocate else "沿用原有视频设置"
    if custom and not allocate:
        label = "按指定的逐镜规格制作"
    elif spec:
        label = MODELS.get(spec["model"], ("已配置模型",))[0] + " · " + spec["resolution"]
    reply = f"{scope}，{label}。" + ("保留已有有效片段。" if keep else "保留旧视频版本。")
    return dict(plan, nodes=["video_generation"], instruction=creative_instruction(plan["instruction"]), scene_indexes=selected,
                video_choice=spec, video_choices=custom, video_budget_fen=amount, reuse_valid=keep,
                keep_existing_video=keep, local_video_plan=True,
                reply=reply + "只处理视频片段，使用已有参考帧。请在预览核对费用。")
