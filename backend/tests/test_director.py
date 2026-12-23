"""Offline contract tests for the conversational planner."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agents.director import Suggestion, library_command, needs_frame_review, plan_message, resume_command
from graphs.studio import DEPS, Settings


class DirectorTests(unittest.TestCase):
    def setUp(self):
        self.context = Settings(user_request="旧主题").model_dump()
        self.prepared = {**self.context, "completed": list(DEPS)[:5],
                         "storyboard": [{"scene_index": i} for i in (1, 2, 3)]}

    @patch("agents.director._suggest", side_effect=AssertionError("exact debug scope should be local"))
    def test_numbered_canvas_steps_are_not_shot_numbers(self, _):
        cases = [
            ("只调试第十步", [10], []),
            ("第 2 镜只跑第 10、11 步", [10, 11], [2]),
            ("只执行第2步和第4步", [2, 4], []),
            ("给第1、3镜重跑步骤10和11", [10, 11], [1, 3]),
            ("只运行第05–11步", list(range(5, 12)), []),
            ("从第4步执行到第6步", [4, 5, 6], []),
            ("执行到第十一步", [1, 2, 3, 4, 5, 10, 11], []),
            ("只调试选中的镜头的第10步", [10], [1, 3]),
            ("禁止生成图片和视频，运行到第11步", [1, 2, 3, 4, 5, 10, 11], []),
        ]
        for message, indexes, shots in cases:
            with self.subTest(message):
                p = plan_message(message, {**self.prepared, "selected_shots": [1, 3]}, use_llm=True)
                self.assertEqual(p["nodes"], [list(DEPS)[n - 1] for n in indexes])
                self.assertEqual(p["scene_indexes"], shots)
                self.assertEqual(p["user_request"], "旧主题")
        p = plan_message("执行全流程，在第05步后暂停", self.prepared)
        self.assertEqual((p["nodes"], p["pause_after"]), (list(DEPS), "storyboard"))
        p = plan_message("运行到第11步，第5步后暂停", self.prepared)
        self.assertEqual((p["nodes"][-1], p["pause_after"]), ("subtitles", "storyboard"))
        p = plan_message("运行到第11步就停下", self.prepared)
        self.assertEqual(p["nodes"][-1], "subtitles")
        for message in ("第10步是什么？", "运行第15步", "执行第11到第5步", "禁止生成视频，运行到第9步",
                        "不要执行第4步", "只运行第10步，在第5步后暂停", "第4镜调试第10步"):
            with self.subTest(message):
                self.assertFalse(plan_message(message, self.prepared)["nodes"])
        quoted = plan_message("第2镜的字幕改成“运行第10步”", self.prepared)
        self.assertEqual(quoted["changes"][0]["value"], "运行第10步")

    def test_chat_accepts_subject_without_classifier_and_keeps_requested_endpoint(self):
        for message in ("帮我生成女孩夏天JK跳舞视频，先完成分镜和素材绑定",
                        "帮我生成女孩夏天JK跳舞视频先完成分镜和素材绑定",
                        "女孩夏天JK跳舞，先完成分镜和素材绑定，暂时不要生成视频"):
            with self.subTest(message=message):
                plan = plan_message(message, Settings().model_dump())
                self.assertEqual(plan["user_request"], "女孩夏天JK跳舞")
                self.assertEqual(plan["nodes"], list(DEPS)[:6])
                self.assertEqual(plan["instruction"], message)
                self.assertFalse(plan.get("real_images") or plan.get("real_video"))

    def test_asset_request_with_music_and_explicit_missing_materials_commands(self):
        plan = plan_message("生成男女主角打戏，先不做视频，只有背景音乐", self.prepared)
        self.assertEqual(plan["nodes"], list(DEPS)[:6])
        self.assertEqual(plan["audio_mode"], "music")
        self.assertFalse(plan["voiceover"])
        for message in ("按照剧本收录缺失素材", "帮我收录剧本缺失的素材", "一键新建缺失素材卡"):
            self.assertEqual(library_command(message, []), {"collect": True})
        for message in ("先分析怎么用素材画布", "不要把男主连到视频", "能否收录缺失素材？"):
            self.assertIsNone(library_command(message, []))
        self.assertIn("notice", library_command("创建男女主角三视图", []))
        cast = [dict(id="a", name="阿衡", aliases=["男主"], kind="role", locked=True),
                dict(id="b", name="小晴", aliases=["女主"], kind="role", locked=True)]
        result = library_command("预览素材画布，女主不出镜，男主在门前", cast)
        self.assertEqual(result["canvas"]["card_ids"], ["a"])
        written = plan_message("查找素材库里的男女主角在老宅打戏，做一个剧本", {**self.prepared, "_cards": cast})
        self.assertEqual(written["nodes"], list(DEPS)[:3])
        self.assertIn("阿衡、小晴", written["reply"])

    def test_new_brief_preserves_creative_details_and_keeps_existing_settings(self):
        context = Settings(duration_seconds=20, scene_count=5, style="胶片", audience="舞蹈爱好者",
                           ratio="16:9", audio_mode="source").model_dump()
        plan = plan_message("拍摄海边独舞视频，黄昏逆光，全身入镜，先做分镜，禁止生图", context)
        self.assertEqual(plan["user_request"], "海边独舞，黄昏逆光，全身入镜")
        self.assertEqual(plan["nodes"], list(DEPS)[:5])
        for key in ("duration_seconds", "scene_count", "style", "audience", "ratio", "voiceover", "audio_mode"):
            self.assertEqual(plan.get(key, context[key]), context[key])

    def test_operations_do_not_become_new_topics(self):
        for context in (self.context, self.prepared):
            for command in ("先完成分镜和素材绑定", "继续", "先把大纲和剧本做出来", "生成整支视频",
                            "只给第2镜生成参考帧", "不要生成跳舞视频，只做分镜", "第1镜生成女孩跳舞视频",
                            "帮我生成第2镜视频，其他镜头不要动", "生成参考图片，保持同一只杯子"):
                with self.subTest(message=command):
                    self.assertEqual(plan_message(command, context)["user_request"], "旧主题")

    def test_select_frame_pair_after_preparation(self):
        message = "做一个15秒的城市夜景宣传视频，设计3个镜头，先生成分镜，然后只给第2个镜头制作首尾帧，暂时不要生成视频"
        plan = plan_message(message, self.context)
        self.assertEqual(plan["nodes"], list(DEPS)[:7])
        self.assertEqual(plan["scene_indexes"], [2])
        self.assertEqual(plan["frame_mode"], "auto")
        self.assertEqual(plan["frame_overrides"], {2: "first_last_frame"})
        self.assertIn("城市夜景", plan["user_request"])
        self.assertEqual((plan["duration_seconds"], plan["scene_count"]), (15, 3))

    @patch("agents.director._suggest", side_effect=AssertionError("unneeded model call"))
    def test_design_questions_are_local_and_do_not_authorize_media(self, _suggest):
        for question in ("分镜设计在要素提取之前，会不会缺失要素？", "没有必要每次都使用首尾帧吧",
                         "哪些镜头需要首尾帧？", "查看每镜要素"):
            plan = plan_message(question, self.prepared, use_llm=True)
            self.assertIn("先从完整剧本提取要素", plan["reply"])
            self.assertFalse(plan["nodes"] or plan["changes"] or plan.get("configure_frames"))
        ctx = {**self.prepared, "completed": list(DEPS)[:6],
               "history": [{"role": "user", "content": line} for line in
                           ("先不生成图片", "哪些镜头需要首尾帧？", "第2镜设置为首尾帧")]}
        self.assertFalse(plan_message("继续", ctx)["nodes"])

    @patch("agents.director._suggest", side_effect=AssertionError("unneeded model call"))
    def test_continuity_questions_use_only_saved_current_records(self, _suggest):
        ctx = {**self.prepared, "valid": {"generate_ref_images": [1, 2]},
               "outputs": {"generate_ref_images": [
                   {"scene_index": i, "generation_metadata": {"asset_reference_count": n}}
                   for i, n in ((1, 0), (2, 1), (3, 0))]},
               "review": {"warnings": ["茶叶未与其他镜头共用基准图"]}}
        for message in ("参考帧生成了6个镜头，主体不一致，后面视频生成也会不一致，怎么解决？", "检查主体一致性"):
            plan = plan_message(message, ctx, use_llm=True)
            self.assertFalse(plan["nodes"] or plan["changes"] or plan.get("configure_frames"))
            self.assertIn("第 1 镜生成时没有输入素材基准图", plan["reply"])
            self.assertIn("茶叶未与其他镜头共用基准图", plan["reply"])
            self.assertIn("设为跨镜基准", plan["reply"])

    @patch("agents.director._suggest", side_effect=AssertionError("unneeded model call"))
    def test_image_limit_questions_do_not_authorize_or_plan_images(self, _suggest):
        ctx = {**self.prepared, "image_limit": 2, "frame_mode": "first_last_frame",
               "completed": list(DEPS)[:6]}
        for message in ("每次真实生图上限 可以调整吗？现在似乎最多两张，", "帮我把生图上限调到6张",
                        "一次最多能生成多少张图片？", "图片生成限额是多少？"):
            plan = plan_message(message, ctx, use_llm=True)
            self.assertFalse(plan["nodes"] or plan["changes"] or plan.get("configure_frames"))
            self.assertIn("上限为 2 张", plan["reply"])
            self.assertIn("当前设置共 6 张，按建议为 3 张", plan["reply"])
            self.assertIn("调整生图上限", plan["reply"])
        ctx["history"] = [{"role": "user", "content": line} for line in ("先不生成图片", "真实生图上限能改吗？")]
        self.assertFalse(plan_message("继续", ctx)["nodes"])
        ctx.update(can_configure=False, image_limit=0)
        answer = plan_message("真实生图额度怎么改", ctx, use_llm=True)["reply"]
        self.assertIn("真实生图已关闭", answer)
        self.assertIn("MEDIA_MAX_REAL_IMAGES", answer)

    @patch("agents.director._suggest", side_effect=AssertionError("unneeded model call"))
    def test_only_change_frame_settings_without_rewriting_shots(self, _suggest):
        ctx = {**self.prepared, "frame_mode": "first_last_frame", "frame_overrides": {3: "first_frame_only"}}
        plan = plan_message("第1、2镜用首尾帧，其余只用首帧", ctx, use_llm=True)
        self.assertTrue(plan["configure_frames"])
        self.assertEqual(plan["frame_mode"], "first_frame_only")
        self.assertEqual(plan["frame_overrides"], {1: "first_last_frame", 2: "first_last_frame"})
        self.assertFalse(plan["nodes"] or plan["changes"] or plan["scene_indexes"])
        second = plan_message("第二镜改为仅首帧", ctx, use_llm=True)
        self.assertEqual(second["scene_indexes"], [2])
        self.assertEqual(second["frame_overrides"], {2: "first_frame_only", 3: "first_frame_only"})
        self.assertEqual(second["frame_mode"], "first_last_frame")
        self.assertFalse(second["changes"])
        automatic = plan_message("参考帧按建议设置，先不出图", ctx, use_llm=True)
        self.assertTrue(automatic["configure_frames"])
        self.assertEqual(automatic["frame_mode"], "auto")
        self.assertFalse(automatic["frame_overrides"])

    def test_frame_language_preserves_media_scope(self):
        plan = plan_message("给第2镜生成首帧，不要尾帧", self.prepared)
        self.assertEqual(plan["nodes"], ["asset_binding", "generate_ref_images"])
        self.assertEqual(plan["frame_overrides"], {2: "first_frame_only"})
        plan = plan_message("第一镜用首帧，第三镜用首尾帧，开始出图", self.prepared)
        self.assertEqual(plan["scene_indexes"], [1, 3])
        self.assertEqual(plan["frame_overrides"], {1: "first_frame_only", 3: "first_last_frame"})
        self.assertEqual(plan["nodes"], ["asset_binding", "generate_ref_images"])
        self.assertFalse(plan["changes"])

    def test_director_respects_endpoint_and_negative(self):
        plan = plan_message("先设计3个分镜，先不出图", self.context)
        self.assertEqual(plan["nodes"], list(DEPS)[:5])
        self.assertEqual(plan_message("做到大纲", self.context)["nodes"], ["brief", "outline_gen"])
        self.assertEqual(plan_message("全流程，禁止生成图片及视频", self.context)["nodes"], list(DEPS)[:6])

    def test_local_edit_keeps_other_results_and_timing(self):
        plan = plan_message("仅把第2镜改成3秒，换个近景", self.prepared)
        self.assertEqual(plan["nodes"], ["storyboard"])
        self.assertEqual(plan["duration_seconds"], 15)
        self.assertEqual(plan["scene_indexes"], [2])
        self.assertEqual(plan["user_request"], "旧主题")

    def test_audio_does_not_rerender_video(self):
        plan = plan_message("只重配第二镜的旁白，不改画面", self.prepared)
        self.assertEqual(plan["nodes"], ["voiceover"])
        self.assertTrue(plan["voiceover"])
        self.assertEqual(plan["scene_indexes"], [2])
        self.assertTrue(plan["local_speech"])
        done = {**self.prepared, "completed": list(DEPS)}
        for message in ("自动完成第2镜配音", "第2镜合成语音", "给第二镜生成旁白 WAV", "用本地语音合成第2镜旁白",
                        "第2镜配音，画面不要动", "离线合成第2镜旁白", "给第2镜生成语音，不拍视频"):
            with self.subTest(message):
                p = plan_message(message, done)
                self.assertTrue(p.get("local_speech"))
                self.assertFalse(p.get("export_mode"))
                self.assertEqual((p["nodes"], p["scene_indexes"]), (["voiceover"], [2]))
        self.assertEqual(plan_message("自动配音并更新字幕", done)["nodes"], ["voiceover", "subtitles"])
        copy = plan_message("只写第2镜的配音文案", done)
        self.assertFalse(copy["local_speech"])
        self.assertEqual(copy["nodes"], ["voiceover"])

    @patch("agents.director._suggest", side_effect=AssertionError("unneeded model call"))
    def test_music_only_keeps_the_topic_and_visual_scope(self, _suggest):
        for context, nodes in [(self.context, ["brief"]), (self.prepared, ["voiceover"])]:
            plan = plan_message("不需要旁白配音，只有背景音乐", context, use_llm=True)
            self.assertEqual(plan["user_request"], "旧主题")
            self.assertEqual(plan["nodes"], nodes)
            self.assertFalse(plan["voiceover"])
            self.assertEqual(plan["audio_mode"], "music")
            self.assertNotIn("旁白配音", plan["reply"])

    def test_remember_previous_shot_and_restrictions(self):
        history = [{"role": "user", "content": "请修改第3镜，先不出图"}]
        ctx = {**self.prepared, "completed": list(DEPS)[:6], "history": history}
        self.assertEqual(plan_message("继续", ctx)["nodes"], [])
        plan = plan_message("现在给这个镜头生成首帧", ctx)
        self.assertEqual(plan["scene_indexes"], [3])
        self.assertEqual(plan["nodes"], ["generate_ref_images"])
        self.assertEqual(plan["frame_mode"], "auto")
        self.assertEqual(plan["frame_overrides"], {3: "first_frame_only"})

    def test_progress_and_continuation(self):
        self.assertEqual(plan_message("继续", self.prepared)["nodes"], ["asset_binding"])
        for message in ("总结项目进度", "暂时不要生成视频", "禁止生成", "第4镜配音", "设计2秒的5个分镜"):
            with self.subTest(message=message):
                self.assertEqual(plan_message(message, self.prepared)["nodes"], [])

    def test_explicit_continuations_never_start_a_new_project_or_ignore_an_extra_constraint(self):
        for text in ("继续未完成的执行", "继续剩下的步骤。", "请接着完成上次的导演任务", "恢复中断的任务"):
            with self.subTest(text):
                self.assertTrue(resume_command(text))
                empty = plan_message(text, self.context)
                self.assertFalse(empty["nodes"])
                self.assertIn("没有可继续", empty["reply"])
        for text in ("继续未完成的执行，不要生成视频", "继续第2镜", "请告诉我如何继续", "把字幕改成“继续”"):
            self.assertFalse(resume_command(text))
        self.assertTrue(resume_command("接着执行"))

    def test_explicit_frame_review_before_production_is_a_gate(self):
        for text in ("先让我看参考图，确认后再生成视频", "先复核首尾帧，再生成视频片段", "参考帧需要我确认后自动完成整片"):
            with self.subTest(text):
                self.assertTrue(needs_frame_review(text))
                self.assertIn("video_generation", plan_message(text, self.context)["nodes"])
        self.assertFalse(needs_frame_review("不用确认参考帧，先做分镜"))
        self.assertFalse(plan_message("复核参考图", self.prepared)["nodes"])

    def test_numbered_clauses_exclusions_and_quoted_commands(self):
        for mode in ("narration", "silent", "music", "source"):
            ctx = {**self.prepared, "audio_mode": mode, "voiceover": mode == "narration"}
            plan = plan_message("第2镜的旁白改为“回来”，先不配音", ctx)
            self.assertEqual(plan["nodes"], [])
            self.assertEqual(plan["changes"][0]["value"], "回来")
            self.assertEqual(plan.get("audio_mode", mode), mode)
        quoted = plan_message("第2镜旁白改成“先不配音，字幕不会消失。”", self.prepared)
        self.assertEqual(quoted["nodes"], ["voiceover", "subtitles"])
        plan = plan_message("第一镜旁白改为“你好”，第二镜旁白改为“再见”", self.prepared)
        self.assertEqual([(r["scene_index"], r["value"]) for r in plan["changes"]], [(1,"你好"), (2,"再见")])
        plan = plan_message("第2镜画面改成海边，不要改第3镜", self.prepared)
        self.assertEqual(plan["scene_indexes"], [2])
        self.assertEqual(len(plan["changes"]), 1)
        plan = plan_message("第2镜旁白改成“给第3镜生成视频，别忘了。”", self.prepared)
        self.assertEqual(plan["scene_indexes"], [2])
        self.assertEqual(plan["nodes"], ["voiceover","subtitles"])
        self.assertEqual(plan["changes"][0]["value"], "给第3镜生成视频，别忘了。")

    def test_canvas_deictic_commands_preserve_exact_selected_scope(self):
        ctx = {**self.prepared, "selected_nodes": ["voiceover", "subtitles"], "selected_shots": [2,3]}
        plan = plan_message("只重跑选中的步骤", ctx)
        self.assertEqual(plan["scene_indexes"], [2,3])
        self.assertEqual(plan["nodes"], ["voiceover","subtitles"])
        self.assertEqual(plan_message("只给当前镜头配音", ctx)["scene_indexes"], [2,3])
        self.assertFalse(plan_message("只给当前镜头配音", self.prepared)["nodes"])
        plan = plan_message("从头重跑全流程", {**self.prepared,"completed":list(DEPS)})
        self.assertEqual(plan["nodes"], list(DEPS))
        self.assertFalse(plan["reuse_valid"])

    def test_camera_preferences_image_counts_and_endpoint(self):
        plan = plan_message("帮我做一条20秒的茶广告，横屏，5个镜头，自动完成", self.context)
        self.assertEqual((plan["ratio"], plan["scene_count"]), ("16:9", 5))
        self.assertEqual(plan["nodes"], list(DEPS))
        plan = plan_message("我想拍一个雨天的小故事，先给大纲", self.context)
        self.assertEqual(plan["nodes"], ["brief", "outline_gen"])
        plan = plan_message("暂不调用视频生成，先生成2张图", self.context)
        self.assertEqual(plan["nodes"][-1], "generate_ref_images")
        self.assertEqual(plan["scene_indexes"], [1])

    def test_full_pipeline_with_optional_audio(self):
        self.assertEqual(plan_message("自动完成整片", self.context)["nodes"], list(DEPS))
        plan = plan_message("全流程，不需要配音", self.prepared)
        self.assertEqual(plan["nodes"], list(DEPS)[5:])
        self.assertFalse(plan["voiceover"])
        self.assertEqual(plan_message("不要配音", self.prepared)["nodes"], ["voiceover"])

    def test_settings_changes_invalidate_the_right_dependencies(self):
        done = {**self.prepared, "completed": list(DEPS)}
        self.assertEqual(plan_message("改成20秒，设计4个分镜", done)["nodes"], list(DEPS)[:5])
        self.assertEqual(plan_message("完成全流程，取消配音", done)["nodes"], list(DEPS)[9:])

    def test_specified_duration_and_multiple_scenes(self):
        plan = plan_message("做一个30秒的短片，设计6个镜头，给第2至4镜制作参考图", self.context)
        self.assertEqual((plan["duration_seconds"], plan["scene_count"]), (30, 6))
        self.assertEqual(plan["scene_indexes"], [2, 3, 4])

    def test_local_export_never_selects_media_generation(self):
        context = {**self.prepared, "local_clips": [1, 2, 3],
                   "history": [{"role": "user", "content": "暂不生成视频"}]}
        for message, mode in (("用现有片段剪辑，保留原声", "source"),
                              ("导出 MP4，加上离线配音", "narration")):
            plan = plan_message(message, context)
            self.assertEqual(plan["export_mode"], mode)
            self.assertTrue(plan["reuse_valid"])
            self.assertEqual(plan["nodes"], list(DEPS)[8:])
        self.assertFalse(plan_message("本地导出 MP4", self.prepared)["nodes"])
        self.assertFalse(plan_message("不要导出 MP4", context)["nodes"])

    def test_export_from_topic_separates_the_brief_from_delivery_controls(self):
        command = "做一条8秒的茶山短片，两个镜头，自动配音，禁止生成视频，交付720p MP4"
        plan = plan_message(command, self.context)
        self.assertIn("茶山", plan["user_request"])
        self.assertNotIn("交付", plan["user_request"])
        self.assertEqual((plan["duration_seconds"], plan["scene_count"]), (8, 2))
        self.assertEqual((plan["export_mode"], plan["export_resolution"]), ("narration", "720p"))
        self.assertEqual(plan["nodes"], list(DEPS)[:5] + list(DEPS)[8:])
        self.assertFalse(plan_message(command, {**self.context, "autonomous": False})["nodes"])
        context = {**self.prepared, "local_clips": [1, 2, 3]}
        for change in ("主题改为茶山", "8秒", "横屏", "4个镜头"):
            with self.subTest(change=change):
                conflict = plan_message(change + "，导出 MP4", context)
                self.assertFalse(conflict["nodes"])
                self.assertIn("原有素材已保留", conflict["reply"])
        self.assertFalse(plan_message("先到剪辑清单，不导出MP4", self.context).get("export_mode"))
        self.assertNotIn("剪辑清单", plan_message("主题是雨巷，先看剪辑清单", self.context)["user_request"])

    @patch("agents.director._suggest")
    def test_suggestion_obeys_explicit_scope_and_tool_allowlist(self, suggest):
        suggest.return_value = Suggestion(nodes=["video_generation"], scene_indexes=[1, 3])
        plan = plan_message("只给第2镜配音，不生成视频", self.prepared, use_llm=True)
        self.assertEqual(plan["nodes"], ["voiceover"])
        self.assertEqual(plan["scene_indexes"], [2])
        suggest.return_value = Suggestion(nodes=["unknown"])
        self.assertEqual(plan_message("重新处理一下", self.context, use_llm=True)["nodes"], [])
        suggest.return_value = Suggestion(nodes=["voiceover"], scene_indexes=[1])
        self.assertEqual(plan_message("换个声线", self.prepared, use_llm=True)["nodes"], ["voiceover"])

    @patch("services.llm.get_llm_service")
    def test_shot_memory_matches_director_prompt_and_planning_boundaries(self, llm):
        note = "第2镜：禁止生成视频，服装用深蓝色"
        ctx = {**self.prepared, "memory": ["全片使用自然光", note],
               "memory_context": {note: {"scene_indexes": [2]}}, "completed": list(DEPS)[:7]}
        llm.return_value.invoke_model.return_value = Suggestion()
        first = plan_message("只给第1镜生成视频", ctx, use_llm=True)
        prompt = llm.return_value.invoke_model.call_args.kwargs["user_prompt"]
        self.assertIn("全片使用自然光", prompt)
        self.assertNotIn("服装用深蓝色", prompt)
        self.assertEqual(first["nodes"], ["video_generation"])
        second = plan_message("只给第2镜生成视频", ctx, use_llm=True)
        self.assertIn("服装用深蓝色", llm.return_value.invoke_model.call_args.kwargs["user_prompt"])
        self.assertFalse(second["nodes"])
        self.assertFalse(plan_message("给第1、2镜生成视频", ctx)["nodes"])

    @patch("services.llm.get_llm_service")
    def test_director_library_tool_limits_observation_to_locked_card_metadata(self, llm):
        cards = [
            dict(id="private-id", name="沈舟", aliases=["男主"], kind="role", version=2, look="青衫",
                 locked=True, references=[dict(view="三视图", key="private-path")], scene_indexes=[]),
            dict(name="隐藏角色", locked=False),
        ]
        context = {**self.prepared, "_cards": cards, "review": {"warnings": [], "advice": "复核"}}
        llm.return_value.invoke_model.side_effect = [Suggestion(inspect=["asset_library"]), Suggestion(reply="已核对")]
        result = plan_message("复核项目", context, use_llm=True)
        self.assertFalse(result["nodes"])
        prompt = llm.return_value.invoke_model.call_args.kwargs["user_prompt"]
        self.assertIn("沈舟", prompt)
        self.assertIn("三视图", prompt)
        self.assertNotIn("隐藏角色", prompt)
        self.assertNotIn("private-", prompt)

    @patch("services.llm.get_llm_service")
    def test_director_can_read_and_review_before_answering(self, llm):
        context = {**self.prepared, "memory": ["使用冷色调"], "outputs": {"story_gen": "深夜归来的渡船。"},
                   "logs": [], "review": {"warnings": [], "advice": "先检查分镜。"}}
        service = llm.return_value
        service.invoke_model.side_effect = [
            Suggestion(inspect=["story_gen", "review"]), Suggestion(inspect=["recent_runs"]),
            Suggestion(reply="加强开场的环境声。"),
        ]
        result = plan_message("复核这份剧本", context, use_llm=True)
        self.assertIn("加强开场", result["reply"])
        self.assertFalse(result["nodes"])
        self.assertEqual(service.invoke_model.call_count, 3)
        final_prompt = service.invoke_model.call_args.kwargs["user_prompt"]
        self.assertIn("深夜归来", final_prompt)
        self.assertIn("使用冷色调", final_prompt)
        self.assertEqual(context["inspected"], ["story_gen", "review", "recent_runs"])


if __name__ == "__main__":
    unittest.main()
