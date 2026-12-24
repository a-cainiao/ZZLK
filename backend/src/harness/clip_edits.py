"""Apply a verified Studio assembly or adoption to an in-memory project."""
from harness.studio import after_edit, merge_output
from services.studio_edit import EditDecision, follow_versions, save_edit


def apply_assembly(state, draft):
    if draft["issues"]:
        raise ValueError("。".join(draft["issues"]))
    state["settings"] = draft["settings"]
    for key in draft["stale"]:
        state["valid"][key] = []
    ids = [row["scene_index"] for row in draft["shots"]]
    merge_output(state, "storyboard", draft["shots"], ids)
    merge_output(state, "video_generation", draft["clips"], ids)
    state["origins"]["storyboard"] = "manual"
    request = draft["request"]
    save_edit(state, EditDecision(revision=request["revision"], cuts=draft["cuts"], instruction=request["instruction"]))
    after_edit(state, "storyboard")
    return f"候选短片建分镜 · {len(ids)} 镜 · 剪辑 {draft['duration']:g} 秒"


def apply_adoption(state, row, proposal, sync_edit):
    i = row["scene_index"]
    merge_output(state, "video_generation", [row], [i])
    if sync_edit:
        follow_versions(state, [row], proposal["edit_changes"])
    after_edit(state, "video_generation", i)
    label = f"采用素材短片到第 {i} 镜 · 入点 {row['clip_in']:g} 秒"
    return label + (" · 同步剪辑" if sync_edit else "")
