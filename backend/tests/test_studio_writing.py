"""Offline checks across the actual studio writing tools, including model fixtures."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agents.creative import Verdict
from agents.specialist import invoke
from graphs.state import StoryboardScene
from graphs.studio import Plan, Settings
from services.llm_types import LLMRawResult
from settings import AppSettings
from tools.production import TOOLS


REQUEST = "帮我生成女孩夏天JK跳舞视频，先完成分镜和素材绑定"
NODES = ["brief", "outline_gen", "story_gen", "key_elements", "storyboard", "asset_binding"]


def dance(**options):
    cfg = Settings(user_request=REQUEST, requirements="全身站画面80%，不用面目或腿部特写。",
                   style="自然写实，主体清晰", audio_mode="music", **options)
    return Plan(nodes=NODES, settings=cfg, instruction=REQUEST, revision=0)


def write(plan):
    output = {}
    for key in plan.nodes:
        ids = list(range(1, plan.settings.scene_count + 1)) if key in NODES[-2:] else [0]
        output[key] = invoke(key, plan, output, ids)[0]
    return output


class WritingTests(unittest.TestCase):
    def test_novel_names_survive_titles_and_an_empty_establishing_shot(self):
        request = "小说改编，男主沈舟和女主柳青在老宅切磋，开场男主独自走进老宅，接着女主走进老宅，最后老宅空无一人"
        result = write(Plan(nodes=NODES, settings=Settings(user_request=request), revision=0))
        self.assertEqual([(row["name"], row["aliases"]) for row in result["key_elements"]],
                         [("沈舟", ["男主"]), ("柳青", ["女主"]), ("老宅", [])])
        self.assertEqual([[asset["name"] for asset in row["assets"]] for row in result["asset_binding"]],
                         [["沈舟", "老宅"], ["柳青", "老宅"], ["老宅"]])
        self.assertNotIn("柳青", result["storyboard"][-1]["first_frame_intent"])

    def test_local_character_titles_do_not_absorb_the_next_action(self):
        request = "男主回老宅。女主推开院门。老宅空无一人。"
        result = write(Plan(nodes=NODES, settings=Settings(user_request=request), revision=0))
        self.assertEqual([row["name"] for row in result["key_elements"]], ["男主", "女主", "老宅"])

    def test_explicit_names_from_the_novel_link_existing_cards_without_editing_them(self):
        request = "小说改编，男主沈舟和女主柳青在老宅相遇，开场男主走到老宅门前，接着女主在老宅等候，最后老宅无人"
        plan = Plan(nodes=NODES, settings=Settings(user_request=request), revision=0)
        cards = [dict(name=name, kind="role", id=str(i)*32, character_id=str(i), match_mode="auto",
                      locked=True, aliases=[], version=1, description="", scene_indexes=[], references=[])
                 for i, name in enumerate(("沈舟", "柳青", "管家"), start=1)]
        result = {"_assets": cards}
        for key in plan.nodes:
            result[key] = invoke(key, plan, result, [1, 2, 3] if key in NODES[-2:] else [0])[0]
        self.assertEqual([[a["name"] for a in row["assets"]] for row in result["asset_binding"]],
                         [["沈舟", "老宅"], ["柳青", "老宅"], ["老宅"]])
        self.assertTrue(all(not card["aliases"] for card in cards))

    def test_original_request_becomes_a_continuous_dance_without_workflow_text(self):
        plan = dance()
        with patch("services.llm.LLMService.invoke_raw", side_effect=AssertionError("unexpected model")):
            result = write(plan)
        self.assertEqual(plan.settings.user_request, REQUEST)
        self.assertEqual(result["brief"]["user_request"], "女孩夏天JK跳舞")
        for bad in ("帮我生成", "素材绑定", "先完成分镜", "关键细节", "展现大纲", "腿部特写镜头"):
            self.assertNotIn(bad, str(result))
        outline, script = result["outline_gen"], result["story_gen"]
        self.assertIn("10–15 秒", outline)
        self.assertIn("仅背景音乐", outline)
        self.assertNotIn("秒", script)
        self.assertNotIn(outline, script)
        shots = result["storyboard"]
        self.assertEqual(len(shots), 3)
        self.assertEqual(len({s["visual_action"] for s in shots}), 3)
        self.assertIn("中线右侧", shots[0]["last_frame_intent"])
        self.assertIn("回到中线", shots[1]["visual_action"])
        self.assertIn("起步位置", shots[-1]["last_frame_intent"])
        for current, following in zip(shots, shots[1:]):
            self.assertEqual(current["last_frame_intent"], following["first_frame_intent"])
        for shot, binding in zip(shots, result["asset_binding"]):
            self.assertEqual(shot["duration"], 5)
            self.assertIn(shot["visual_action"], script)
            self.assertNotIn(shot["visual_action"], outline)
            self.assertEqual(shot["shot_type"], "全身全景")
            self.assertFalse(shot["dialogue_or_voiceover"] or shot["sfx"])
            for field in ("description", "ai_visual_prompt", "first_frame_intent", "last_frame_intent", "seedance_prompt"):
                self.assertIn("80%", shot[field])
                self.assertNotIn("特写", shot[field])
                self.assertEqual(shot[field].count("JK 风格制服"), 1)
            self.assertEqual({a["kind"] for a in binding["assets"]}, {"role", "object", "scene"})
            self.assertEqual([a["id"] for a in binding["assets"]], shot["element_ids"])
        self.assertEqual(invoke("storyboard", plan, result, [2])[0], [shots[1]])

    def test_directed_sequence_supersedes_the_builtin_actions(self):
        plan = dance()
        plan.settings.requirements += "开场侧身轻点脚尖，接着踏步向前，最后挥手谢幕。"
        result = write(plan)
        self.assertEqual([s["visual_action"] for s in result["storyboard"]],
                         ["侧身轻点脚尖", "踏步向前", "挥手谢幕"])
        self.assertNotIn("回旋", result["outline_gen"] + result["story_gen"])
        self.assertTrue(all("80%" in s["description"] for s in result["storyboard"]))

    def test_action_is_not_repeated_as_a_scene_or_character_name(self):
        topic = "一只小猫跳上窗台"
        plan = Plan(nodes=NODES, settings=Settings(user_request=topic, audio_mode="silent"), revision=0)
        result = write(plan)
        self.assertEqual(result["story_gen"].count(topic), 1)
        self.assertEqual([e["name"] for e in result["key_elements"]], ["一只小猫", "窗台"])
        self.assertIn(topic, result["storyboard"][1]["visual_action"])
        self.assertTrue(all(not s["dialogue_or_voiceover"] for s in result["storyboard"]))

    def test_model_writing_passes_creative_constraints_and_repairs_only_bad_outputs(self):
        plan = dance(scene_count=1, duration_seconds=5)
        plan.use_llm = True
        prompts = []
        brief = dict(concept="夏日舞曲", hook="双脚并拢", visual_style="林间暖光",
                     sound_design="轻快配乐", ending="挥手作别")
        outline = "开场并步，回旋归位，挥手作别。"
        script = "舞者面向镜头，右脚向右迈出，转过一圈后并脚，挥手作别。"
        responses = {
            "studio_brief": [brief],
            "outline": ["开场用脸部特写。", outline],
            "story": [outline, script],
            "elements": [[dict(type="role", name="舞者")]],
            "storyboard": [[dict(scene_index=1, description="舞者并步", shot_type="半身近景")],
                           [dict(scene_index=1, description="舞者并步", shot_type="全景",
                                 first_frame_intent="双脚并拢", element_ids=["role_1"])]],
            "studio_review": [dict(accepted=True, feedback="全身入画")],
        }

        def respond(**kwargs):
            purpose = kwargs["purpose"]
            prompts.append((purpose, kwargs["user_prompt"]))
            data = responses[purpose].pop(0)
            return LLMRawResult(text=data if isinstance(data, str) else json.dumps(data, ensure_ascii=False),
                                provider="mock", model="fixture")

        with patch("services.llm.get_settings", return_value=AppSettings()), patch(
                "services.llm.LLMService.invoke_raw", side_effect=respond):
            result = write(plan)
        self.assertTrue(all(not values for values in responses.values()))
        for purpose, text in prompts:
            self.assertNotIn("先完成分镜", text)
            self.assertNotIn("帮我生成", text)
            if purpose != "elements":
                self.assertIn("女孩夏天JK跳舞", text)
                self.assertIn("80%", text)
        self.assertIn("剧本与大纲相同", dict(prompts)["story"])
        self.assertIn("分镜构图不符", dict(prompts)["storyboard"])
        self.assertIn(script, dict(prompts)["storyboard"])
        shot, = result["storyboard"]
        self.assertIn("80%", shot["first_frame_intent"])
        self.assertNotIn(brief["ending"], shot["requirements"])
        self.assertNotIn(brief["hook"], shot["requirements"])

    def test_partial_title_revision_does_not_overwrite_action_or_prompt(self):
        plan = dance()
        inputs = write(plan)
        plan.use_llm = True
        replacement = StoryboardScene(scene_index=2, title="林间回旋")
        with patch("tools.production.revise", return_value=[replacement]), patch(
                "agents.specialist.critique", return_value=Verdict(accepted=True, feedback="仅更新标题")):
            rows = invoke("storyboard", plan, inputs, [2])[0]
        self.assertEqual(rows, [dict(inputs["storyboard"][1], title="林间回旋")])

    def test_repeated_echo_stops_before_later_steps(self):
        plan = dance()
        plan.use_llm = True
        with patch.dict(TOOLS, story_gen=lambda task: task.inputs["outline_gen"]):
            with self.assertRaisesRegex(ValueError, "剧本与大纲相同.*已停止"):
                invoke("story_gen", plan, {"outline_gen": "从静立到回旋。"}, [0])


if __name__ == "__main__":
    unittest.main()
