"""Online, image/text-input estimates. The provider bills usage, not the estimate.

Price source https://console.volcengine.com/ark/region:cn-beijing/docs/model-pricing
"""
from __future__ import annotations

from services.seedance import FAST, MINI, STANDARD, PIXELS, VideoDefaults, shot_spec, validate_spec

PRICE_DATE = "2026-12-16"
# CNY per million completion tokens for requests without an input VIDEO.
_RATES = {
    MINI: {"480p": 23, "720p": 23},
    FAST: {"480p": 37, "720p": 37},
    STANDARD: {"480p": 46, "720p": 46, "1080p": 51, "4k": 26},
}


def cost_fen(model: str, resolution: str, tokens: int) -> int | None:
    rate = _RATES.get(model, {}).get(resolution)
    # Round each clip to the nearest fen (half up) before summing the displayed line items.
    return (tokens * rate + 5000) // 10000 if rate else None


def estimated_tokens(resolution: str, ratio: str, seconds: int) -> int:
    width, height = PIXELS[ratio][resolution]
    return width * height * 24 * seconds // 1024


def quote(model: str, resolution: str, ratio: str, duration: int) -> dict:
    item = dict(model=model, resolution=resolution, ratio=ratio, duration=duration,
                estimated_fen=None, estimated_tokens=None, size="", price_date=PRICE_DATE)
    if resolution in _RATES.get(model, {}) and ratio in PIXELS and 4 <= duration <= 15:
        width, height = PIXELS[ratio][resolution]
        tokens = estimated_tokens(resolution, ratio, duration)
        item.update(estimated_fen=cost_fen(model, resolution, tokens), estimated_tokens=tokens,
                    size=f"{width}×{height}")
    return item


def shot_quote(model: str, resolution: str, ratio: str, seconds: int, pad_short: bool) -> dict:
    """The provider receives the requested length. The edit keeps the original shot length."""
    short = model in _RATES and 1 <= seconds < 4
    requested = 4 if short and pad_short else seconds
    return {**quote(model, resolution, ratio, requested), "duration": seconds,
            "request_duration": requested, "short": short}


def video_catalog(defaults: VideoDefaults) -> dict:
    """Price comparisons and billable previews must use the same grid and rates."""
    catalog = defaults.catalog()
    for model in catalog["models"]:
        model["sample_fen"] = {
            ratio: {size: quote(model["id"], size, ratio, 5)["estimated_fen"] for size in model["resolutions"]}
            for ratio in PIXELS
        }
    return {**catalog, "price_date": PRICE_DATE}


def effective_budget(defaults: VideoDefaults, requested: int | None) -> int | None:
    return min((n for n in (defaults.budget_fen, requested) if n is not None), default=None)


def budget_issue(estimate: int | None, budget: int | None) -> str:
    if budget is None:
        return ""
    if estimate is None:
        return "无法核算本次视频费用，不能在预算限制下提交。请检查模型和时长。"
    if estimate > budget:
        return f"视频预估 ¥{estimate / 100:.2f}，超过本次预算 ¥{budget / 100:.2f}，请降低规格或减少镜头。"
    return ""


def video_plan(plan, state, scopes: dict, frame_plan: dict, defaults: VideoDefaults) -> dict:
    """Quote only effective work. New or regenerated shots get provisional duration estimates."""
    shots = {s["scene_index"]: s for s in state["outputs"].get("storyboard", [])}
    cfg = plan.settings
    base, extra = divmod(cfg.duration_seconds, cfg.scene_count)
    items, issues = [], []
    budget = effective_budget(defaults, plan.video_budget_fen)
    for i in scopes.get("video_generation", []):
        provisional = i in scopes.get("storyboard", []) or i not in shots
        seconds = base + int(i <= extra) if provisional else shots[i]["duration"]
        model, resolution = shot_spec(plan, i, defaults)
        item = shot_quote(model, resolution, cfg.ratio, seconds, plan.pad_short_video)
        try:
            validate_spec(model, resolution, item["request_duration"])
        except ValueError as exc:
            issues.append(f"第 {i} 镜{exc}")
        items.append(dict(**item, scene_index=i, mode=frame_plan[i]["mode"], provisional=provisional))
    estimates = [item["estimated_fen"] for item in items]
    total = sum(estimates) if None not in estimates else None
    if items and (problem := budget_issue(total, budget)):
        issues.append(problem)
    return dict(items=items, estimated_fen=total, budget_fen=budget, issues=issues,
                seconds=sum(item["duration"] for item in items),
                request_seconds=sum(item["request_duration"] for item in items), price_date=PRICE_DATE)


def describe(items: list[dict]) -> str:
    profiles = list(dict.fromkeys(f"{row['model']} · {row['resolution']}" for row in items))
    return "火山方舟 · " + "、".join(profiles)
