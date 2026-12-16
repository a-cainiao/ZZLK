"""Offline tests for the one-tool specialist boundary and targeted repair."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agents.creative import Verdict
from agents.specialist import invoke
from graphs.state import StoryboardScene
from graphs.studio import Plan, Settings
from services.llm_types import LLMStructuredParseError
from tools.production import TOOLS


def plan(*nodes):
    return Plan(nodes=list(nodes), settings=Settings(), revision=0, instruction="采用近景")


class SpecialistTests(unittest.TestCase):
    def test_memory_based_tea_identity_survives_extraction_and_binding(self):
        original = Plan(nodes=["brief", "outline_gen", "story_gen", "key_elements", "storyboard", "asset_binding"],
                        settings=Settings(user_request="泡茶", scene_count=6, duration_seconds=30), revision=0)
        inputs = {"_memory": ["同一只白瓷杯，同一份三片龙井"]}
        for key in original.nodes:
            ids = list(range(1, 7)) if key in {"storyboard", "asset_binding"} else [0]
            inputs[key] = invoke(key, original, inputs, ids)[0]
        for shot in inputs["asset_binding"]:
            self.assertEqual([a["name"] for a in shot["assets"] if a["kind"] == "object"], ["白瓷杯", "三片龙井"])

    def test_storyboard_critic_can_request_one_scoped_revision(self):
        original = plan("storyboard")
        original.use_llm = True
        tool = Mock(side_effect=[[{"scene_index": 2, "description": text}]
                                 for text in ("海风向东", "海风向西")])
        comments = [Verdict(accepted=False, feedback="第二镜的风向应与开场一致"),
                    Verdict(accepted=True, feedback="风向已统一")]
        with patch.dict(TOOLS, storyboard=tool), patch("agents.specialist.critique", side_effect=comments) as reviewer:
            rows, detail, _ = invoke("storyboard", original, {}, [2])
        self.assertEqual(tool.call_count, 2)
        self.assertEqual(reviewer.call_count, 2)
        self.assertIn("第二镜的风向", tool.call_args.args[0].plan.instruction)
        self.assertEqual(tool.call_args.args[0].inputs["_repair_draft"][0]["description"], "海风向东")
        self.assertIn("风向已统一", detail)
        self.assertEqual(rows[0]["scene_index"], 2)
        self.assertEqual(rows[0]["description"], "海风向西")

    def test_local_revision_and_review_share_only_the_adjacent_frame_states(self):
        original = plan("storyboard")
        original.use_llm = True
        original.settings.scene_count = 4
        shots = [
            dict(scene_index=1, last_frame_intent="壶嘴靠近杯口", first_frame_intent="PRIVATE", caption="PRIVATE"),
            dict(scene_index=2, description="往茶杯注水", duration=5),
            dict(scene_index=3, first_frame_intent="水位过半", last_frame_intent="PRIVATE", dialogue_or_voiceover="PRIVATE"),
            dict(scene_index=4, first_frame_intent="PRIVATE", last_frame_intent="PRIVATE"),
        ]
        inputs = dict(storyboard=shots, story_gen="倒水至半杯。", key_elements=[dict(type="object", name="茶杯")])
        candidate = StoryboardScene(scene_index=2, description="茶杯内的水位缓慢升高")
        with patch("agents.creative._consult", side_effect=[
            [candidate], Verdict(accepted=True, feedback="第2镜与相邻镜头水位衔接一致")
        ]) as consult:
            rows, _, _ = invoke("storyboard", original, inputs, [2])
        self.assertEqual([call.args[0] for call in consult.call_args_list], ["revise", "review"])
        for call in consult.call_args_list:
            context = call.args[2]
            self.assertEqual(context["story"], inputs["story_gen"])
            self.assertEqual(context["selected"], [2])
            self.assertEqual([s["scene_index"] for s in context["storyboard"]], [2])
            self.assertEqual([s["scene_index"] for s in context["neighbors"]], [1, 3])
            self.assertEqual(context["neighbors"][0]["last_frame_intent"], "壶嘴靠近杯口")
            self.assertEqual(context["neighbors"][1]["first_frame_intent"], "水位过半")
            self.assertNotIn("PRIVATE", str(context))
        self.assertEqual(rows[0]["element_ids"], ["object_1"])
        self.assertEqual(consult.call_args.args[2]["storyboard"], rows)
        self.assertEqual(shots[1]["description"], "往茶杯注水")

    def test_invalid_critic_response_stops_without_rewriting_or_exposing_raw_data(self):
        original = plan("storyboard")
        original.use_llm = True
        tool = Mock(return_value=[dict(scene_index=2, description="茶杯升起热气")])
        failure = LLMStructuredParseError(provider="mock", model="test", purpose="studio_review",
                                          message="parse failed", raw_text="PRIVATE")
        with patch.dict(TOOLS, storyboard=tool), patch("agents.specialist.critique", side_effect=failure) as review:
            with self.assertRaisesRegex(ValueError, "复核.*已停止") as error:
                invoke("storyboard", original, {}, [2])
        self.assertNotIn("PRIVATE", str(error.exception))
        tool.assert_called_once()
        review.assert_called_once()

    def test_rejected_full_storyboard_revises_the_draft_instead_of_starting_over(self):
        original = plan("storyboard")
        original.use_llm = True
        original.settings = Settings(scene_count=1, duration_seconds=5)
        first = StoryboardScene(scene_index=1, description="茶杯特写", first_frame_intent="水位过半")
        correction = StoryboardScene(scene_index=1, first_frame_intent="杯中还没有水")
        responses = [Verdict(accepted=False, feedback="首帧应从空杯开始"), [correction],
                     Verdict(accepted=True, feedback="第1镜已从空杯开始")]
        with patch("tools.production.storyboard_node", return_value={"storyboard": [first]}) as generate, patch(
                "agents.creative._consult", side_effect=responses) as consult:
            rows, _, _ = invoke("storyboard", original, {"story_gen": "将水倒进空杯。"}, [1])
        generate.assert_called_once()
        self.assertEqual([call.args[0] for call in consult.call_args_list], ["review", "revise", "review"])
        self.assertEqual(consult.call_args_list[1].args[2]["storyboard"][0]["first_frame_intent"], "水位过半")
        self.assertEqual(rows[0]["first_frame_intent"], "杯中还没有水")
        self.assertEqual(rows[0]["description"], "茶杯特写")

    def test_basic_defects_repaired_before_critic_without_overriding_empty_element_list(self):
        original = plan("storyboard")
        original.use_llm = True
        inputs = dict(key_elements=[dict(type="object", name="茶杯")])
        valid = [dict(scene_index=1, description="茶杯近景", element_ids=["object_1", "object_1"]),
                 dict(scene_index=2, description="移向窗外，茶杯已出画", element_ids=[])]
        for bad, reason in (
            ([dict(scene_index=1), valid[1]], "缺少画面"),
            ([valid[0], dict(valid[0], scene_index=2)], "完全重复"),
            ([dict(valid[0], element_ids=["unknown"]), valid[1]], "清单"),
            (ValueError("分镜构图不符，第 1 镜要求全身"), "要求全身"),
        ):
            tool = Mock(side_effect=[bad, valid])
            verdict = Verdict(accepted=True, feedback="两镜关联的茶杯符合剧本")
            with self.subTest(reason=reason), patch.dict(TOOLS, storyboard=tool), patch(
                    "agents.specialist.critique", return_value=verdict) as review:
                rows, _, _ = invoke("storyboard", original, inputs, [1, 2])
                self.assertEqual(tool.call_count, 2)
                self.assertIn(reason, tool.call_args.args[0].plan.instruction)
                review.assert_called_once()
                self.assertEqual([s["element_ids"] for s in rows], [["object_1"], []])

    def test_invalid_element_names_stop_without_repeating_extraction(self):
        for names in ([" "], ["茶杯", " 茶杯 "], ["长" * 201]):
            tool = Mock(return_value=[dict(type="object", name=name) for name in names])
            with self.subTest(names=names), patch.dict(TOOLS, key_elements=tool):
                with self.assertRaisesRegex(ValueError, "要素名称"):
                    invoke("key_elements", plan("key_elements"), {}, [0])
                tool.assert_called_once()

    def test_repair_is_local_and_uses_previous_defect(self):
        original = plan("storyboard", "video_generation")
        tool = Mock(side_effect=[[{"scene_index": 1}], [{"scene_index": 2, "description": "近景"}]])
        with patch.dict(TOOLS, storyboard=tool):
            rows, detail, duration = invoke("storyboard", original, {}, [2])
        self.assertEqual(rows[0]["scene_index"], 2)
        self.assertEqual(tool.call_count, 2)
        retry = tool.call_args.args[0]
        self.assertIn("镜头编号 [2]", retry.plan.instruction)
        self.assertEqual(retry.plan.nodes, ["storyboard"])
        self.assertEqual(original.instruction, "采用近景")
        self.assertIn("修正后复核通过", detail)
        self.assertGreaterEqual(duration, 0)

    def test_stop_after_one_repair_without_echoing_raw_data(self):
        error = LLMStructuredParseError(provider="mock", model="test", purpose="storyboard",
                                        message="parse failed", raw_text="PRIVATE")
        tool = Mock(side_effect=error)
        with patch.dict(TOOLS, storyboard=tool), self.assertRaisesRegex(ValueError, "已停止") as caught:
            invoke("storyboard", plan("storyboard"), {}, [1])
        self.assertNotIn("PRIVATE", str(caught.exception))
        self.assertEqual(tool.call_count, 2)

    def test_media_and_system_failures_are_never_retried(self):
        for key in ("generate_ref_images", "video_generation", "voiceover"):
            tool = Mock(return_value=[])
            with self.subTest(key=key), patch.dict(TOOLS, {key: tool}), self.assertRaises(ValueError):
                invoke(key, plan(key), {}, [1])
            tool.assert_called_once()
        for failure in (TimeoutError(), ValueError("配置错误")):
            tool = Mock(side_effect=failure)
            with patch.dict(TOOLS, storyboard=tool), self.assertRaises(type(failure)):
                invoke("storyboard", plan("storyboard"), {}, [2])
            tool.assert_called_once()

    def test_inputs_and_memory_are_restricted_to_one_task(self):
        inputs = {"storyboard": [{"scene_index": 1}, {"scene_index": 2}], "outline_gen": "unrelated"}

        def voice(task):
            self.assertEqual(task.inputs, {"storyboard": [{"scene_index": 2}]})
            task.inputs.clear()
            return [{"scene_index": 2}]

        with patch.dict(TOOLS, voiceover=voice):
            records = [invoke("voiceover", plan("voiceover"), inputs, [2])[1] for _ in range(2)]
        self.assertNotEqual(*records)
        self.assertTrue(all("声音" in row for row in records))
        self.assertEqual(len(inputs), 2)
        with self.assertRaisesRegex(ValueError, "未授权"):
            invoke("video_generation", plan("voiceover"), inputs, [2])

    def test_subtitle_timing_still_uses_previous_shot_duration(self):
        inputs = {"storyboard": [{"scene_index": 1, "duration": 3}, {"scene_index": 2, "duration": 5}],
                  "voiceover": [{"scene_index": 2, "text": "字幕"}]}
        rows, _, _ = invoke("subtitles", plan("subtitles"), inputs, [2])
        self.assertEqual(rows, [{"scene_index": 2, "text": "字幕", "start": 3, "end": 8}])


if __name__ == "__main__":
    unittest.main()
