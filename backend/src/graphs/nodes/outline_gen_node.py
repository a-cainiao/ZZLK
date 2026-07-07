"""Video/story outline generation node."""
from __future__ import annotations

from graphs.nodes.common import feedback_context, load_prompt, model_config_for_stage
from graphs.state import GlobalState
from services.llm import get_llm_service, render_prompt


_COMPLETE_END_CHARS = frozenset("。！？.!?”’」』）】)")
_INCOMPLETE_END_CHARS = frozenset("，、；：:（([{【《“‘")
_TRUNCATED_FINISH_REASONS = {
    "length",
    "max_tokens",
    "max_output_tokens",
    "max_completion_tokens",
}


def outline_gen_node(state: GlobalState) -> dict:
    prompt = load_prompt("outline_gen")
    plan = state.production_plan
    extra_context = "\n".join(
        item
        for item in [
            f"制作方案: {plan.model_dump()}" if plan.model_dump(exclude_defaults=True) else "",
            f"通用视频要求: {'；'.join(state.common_video_requirements)}" if state.common_video_requirements else "",
            feedback_context(state.human_feedback, stage="outline_gen"),
        ]
        if item
    )
    user_prompt = render_prompt(prompt.user, {"user_request": state.user_request})
    if extra_context:
        user_prompt = f"{user_prompt}\n\n补充上下文:\n{extra_context}"
    result = get_llm_service(model_config_for_stage(state, "outline_gen")).invoke_raw(
        system_prompt=prompt.system,
        user_prompt=user_prompt,
        purpose="outline",
    )
    outline = result.text.strip()
    _ensure_complete_text(outline, finish_reason=result.finish_reason, stage_name="outline_gen", artifact_name="大纲")
    return {"outline": outline}


def _ensure_complete_text(text: str, *, finish_reason: str | None, stage_name: str, artifact_name: str) -> None:
    if not text:
        raise ValueError(f"{artifact_name}生成结果为空，请重试 {stage_name} 节点。")

    normalized_reason = (finish_reason or "").strip().lower()
    if normalized_reason in _TRUNCATED_FINISH_REASONS:
        raise ValueError(f"{artifact_name}生成疑似被模型输出上限截断，finish_reason={finish_reason}，请显式设置更大的 LLM_MAX_TOKENS 后重试。")

    stripped = text.rstrip()
    last_char = stripped[-1]
    if last_char in _INCOMPLETE_END_CHARS or _looks_like_dangling_fragment(stripped):
        raise ValueError(f"{artifact_name}生成疑似未完成：结尾缺少完整收束标点，请重试 {stage_name} 节点后再继续。")


def _looks_like_dangling_fragment(text: str) -> bool:
    if text[-1] in _COMPLETE_END_CHARS:
        return False

    weak_boundary_index = max(text.rfind(char) for char in "，、；：:")
    strong_boundary_index = max(text.rfind(char) for char in _COMPLETE_END_CHARS)
    if weak_boundary_index <= strong_boundary_index:
        return False

    tail = text[weak_boundary_index + 1 :].strip()
    return 0 < len(tail) <= 2
