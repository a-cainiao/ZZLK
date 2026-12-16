"""Local brief extraction, precedence and timing constraints without a provider."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agents.auto_brief import extract_explicit, resolve_brief


class BriefTests(unittest.TestCase):
    def test_extracts_explicit_choices_in_natural_chinese(self):
        text = "面向上班族的治愈系短片，时长一分半、六个镜头，横屏，风格为水墨国风，纯 BGM 无旁白"
        expected = dict(duration_seconds=90, scene_count=6, ratio="16:9", style="水墨国风",
                        audience="上班族", audio_mode="music")
        self.assertEqual(extract_explicit(text), expected)
        self.assertEqual(resolve_brief(text), {"values": expected, "sources": dict.fromkeys(expected, "text")})
        self.assertEqual(extract_explicit("做一条 30 秒 6 个镜头的片子，正方形"),
                         dict(duration_seconds=30, scene_count=6, ratio="1:1"))
        self.assertEqual(extract_explicit("给小朋友看的水彩风格短片，竖版"),
                         dict(style="水彩", audience="小朋友", ratio="9:16"))
        self.assertEqual(extract_explicit("风格：定格动画，目标受众：18-30岁都市白领"),
                         dict(style="定格动画", audience="18-30岁都市白领"))

    def test_numerals_ratios_and_units(self):
        for phrase, expected in (
            ("片长半分钟", 30), ("一分半钟", 90), ("1.5分钟", 90), ("一分二十秒", 80),
            ("两分钟零五秒", 125), ("五十秒", 50), ("十分钟三十秒", 630),
            ("一千八百秒", 1800), ("60s", 60), ("９０秒", 90),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(extract_explicit(phrase), {"duration_seconds": expected})
        for phrase in ("十二镜", "12个分镜", "十二个镜头", "分镜数为12", "镜头总数十二"):
            self.assertEqual(extract_explicit(phrase), {"scene_count": 12})
        for phrase, ratio in (("16：9", "16:9"), ("横版", "16:9"), ("9 比 16", "9:16"),
                              ("竖屏", "9:16"), ("1:1", "1:1"), ("一比一", "1:1")):
            self.assertEqual(extract_explicit(phrase), {"ratio": ratio})

    def test_shot_edits_are_not_project_timing(self):
        for text in ("第2镜改成3秒", "单镜头时长五秒", "每个镜头控制在4秒", "镜头2延长至七秒",
                     "第1、2、3镜各6秒", "第二个分镜改成3秒", "第4到6镜", "只给第2镜配音",
                     "第一镜旁白改成“做一个30秒6镜的短片”", "前3秒开场", "开场五秒，停留2秒",
                     "镜头平均5秒", "镜头时长控制在5秒左右", "前3个镜头各2秒", "第2镜共4秒",
                     "第一、二镜改为静音", "镜头二切换成原声", "第3秒开始"):
            with self.subTest(text=text):
                self.assertEqual(extract_explicit(text), {})
        self.assertEqual(extract_explicit("时长30秒，共6镜，第2镜只有4秒，第三镜5秒"),
                         {"duration_seconds": 30, "scene_count": 6})
        self.assertEqual(extract_explicit("每镜5秒，全片30秒，设计六个分镜"),
                         {"duration_seconds": 30, "scene_count": 6})
        self.assertEqual(extract_explicit("30秒6个镜头，每个5秒"), {"duration_seconds": 30, "scene_count": 6})
        self.assertEqual(extract_explicit("第一人称拍15秒的短片"), {"duration_seconds": 15})

    def test_audio_explicit_exclusions(self):
        for mode, texts in {
            "music": ("纯 BGM，无旁白", "不要配音，只用轻音乐", "纯音乐", "背景音乐，不需要旁白",
                      "不要自动配音，只放BGM", "不需要配音和旁白，仅保留配乐", "不要添加任何旁白，用轻音乐"),
            "silent": ("静音", "纯画面", "无声版", "不要任何声音", "无配乐无旁白"),
            "source": ("用现场原声", "只留环境音", "不需要旁白", "无配音", "保留原声，不要音乐"),
            "narration": ("需要女声旁白", "男声解说配BGM", "画外音", "加上配音"),
        }.items():
            for text in texts:
                with self.subTest(text=text):
                    self.assertEqual(extract_explicit(text), {"audio_mode": mode})
        self.assertEqual(resolve_brief("男声旁白的短片", "不要旁白，纯BGM")["values"]["audio_mode"], "music")
        self.assertEqual(resolve_brief("男声旁白的短片", "只有背景音乐")["values"]["audio_mode"], "music")
        self.assertNotEqual(resolve_brief("茶园", "不要音乐")["values"]["audio_mode"], "music")

    def test_sound_choices_support_compound_labels_and_postposed_negation(self):
        for text in ("不要旁白配音，只要背景音乐", "旁白配音不需要，只留 BGM", "不用旁白，只放轻音乐",
                     "旁白和配音都不要，采用背景音乐", "不要人声旁白，用纯配乐", "纯配乐", "不配音纯音乐"):
            with self.subTest(text=text):
                self.assertEqual(extract_explicit(text), {"audio_mode": "music"})
        for text in ("旁白配音不需要", "配音：不需要", "配音和解说暂时都不用", "旁白不要，保留原声"):
            with self.subTest(text=text):
                self.assertEqual(extract_explicit(text), {"audio_mode": "source"})
        self.assertEqual(extract_explicit("旁白不要太多"), {"audio_mode": "narration"})
        self.assertEqual(extract_explicit("旁白不需要背景音乐"), {"audio_mode": "narration"})
        self.assertEqual(extract_explicit("旁白配音不要，音乐也不需要"), {"audio_mode": "silent"})
        self.assertEqual(extract_explicit("背景音乐和旁白都不要"), {"audio_mode": "silent"})
        self.assertEqual(extract_explicit("面向都市女性 不需要旁白配音 只放轻音乐"),
                         {"audience": "都市女性", "audio_mode": "music"})

    def test_age_groups_and_themes_do_not_override_other_choices(self):
        for text, audience in (
            ("面向18到25岁的年轻观众", "18到25岁的年轻观众"), ("给3-6岁的小朋友看的音乐盒故事", "3-6岁的小朋友"),
            ("18–35岁的都市白领", "18–35岁的都市白领"), ("适合6至12岁儿童观看", "6至12岁儿童"),
            ("受众为喜欢音乐的年轻人", "喜欢音乐的年轻人"), ("面向普通观众的视频", "普通观众"),
            ("年龄段：20-35岁", "20-35岁"), ("适合18岁以上的观众", "18岁以上的观众"),
        ):
            with self.subTest(text=text):
                self.assertEqual(extract_explicit(text), {"audience": audience})
        for text in ("一个18岁女孩的旅途", "音乐盒在桌上旋转", "音乐节的一天", "音乐家的故事", "适合抖音发布"):
            self.assertEqual(extract_explicit(text), {})

    def test_automatic_descriptors_do_not_block_recommendations(self):
        for text in ("风格自动/观众自动", "风格：自动，观众：自动", "风格自动选择，目标受众自动推荐",
                     "风格让AI自动推荐，受众不限", "风格和受众你来定", "自动规划风格、受众、配音",
                     "时长镜头数让AI自己判断，风格目标观众自动", "风格和目标观众让 AI 自己判断",
                     "时长、镜头数、风格、目标观众、旁白配音都由AI决定"):
            with self.subTest(text=text):
                self.assertEqual(extract_explicit(text), {})
                result = resolve_brief("晨光中的竹林", text, suggestion={"style": "工笔", "audience": "美术生"})
                self.assertEqual((result["sources"]["style"], result["sources"]["audience"]), ("ai", "ai"))

    def test_all_fields_in_a_sentence(self):
        self.assertEqual(extract_explicit("时长26秒 一共9个镜头 画面风格自然 目标观众爱喝茶的人 只要背景音乐"),
                         dict(duration_seconds=26, scene_count=9, style="自然", audience="爱喝茶的人", audio_mode="music"))

    def test_one_take_and_per_shot_durations(self):
        self.assertEqual(extract_explicit("一镜到底"), {"scene_count": 1})
        self.assertEqual(extract_explicit("一镜到底拍35秒"), {"scene_count": 1, "duration_seconds": 35})
        self.assertEqual(extract_explicit("每个镜头 5 秒"), {})
        self.assertEqual(extract_explicit("镜头 1 5 秒"), {})
        self.assertEqual(extract_explicit("每个镜头 5 秒，整支片子 30 秒"), {"duration_seconds": 30})
        self.assertEqual(extract_explicit("六个镜头，每个镜头5秒，统一镜头风格"), {"scene_count": 6})
        self.assertEqual(extract_explicit("上一个镜头，接到下一镜"), {})
        with self.assertRaisesRegex(ValueError, "每镜"):
            resolve_brief("一镜到底拍一分半")

    def test_local_defaults_and_topic_inference(self):
        for text in ("晨光中的竹林", "查看本地参考图"):
            self.assertEqual(extract_explicit(text), {})
            resolved = resolve_brief(text)
            self.assertEqual(set(resolved["values"]), set(resolved["sources"]))
            self.assertEqual(set(resolved["sources"].values()), {"local"})
            values = resolved["values"]
            self.assertEqual((values["duration_seconds"], values["scene_count"], values["ratio"]), (15, 3, "9:16"))
            self.assertTrue(values["style"] and values["audience"])
        self.assertEqual(resolve_brief("晨光中的竹林")["values"]["audio_mode"], "music")
        self.assertEqual(resolve_brief("咖啡萃取入门教程")["values"]["audio_mode"], "narration")
        self.assertEqual(resolve_brief("牧民日常访谈")["values"]["audio_mode"], "source")

    def test_independent_precedence_and_typed_fallback(self):
        overrides = {"scene_count": 8, "audio_mode": "source", "style": " ", "ratio": None}
        suggestion = {"scene_count": 3, "duration_seconds": 60, "ratio": "9:16", "style": "胶片",
                      "audience": "旅行爱好者", "audio_mode": "narration", "ignore": "irrelevant"}
        actual = resolve_brief("30秒6镜，竖屏", "横屏，静音", overrides, suggestion)
        self.assertEqual(actual["values"], dict(scene_count=8, duration_seconds=30, ratio="16:9", style="胶片",
                                                audience="旅行爱好者", audio_mode="source"))
        self.assertEqual(actual["sources"], dict(scene_count="manual", duration_seconds="text", ratio="text",
                                                 style="ai", audience="ai", audio_mode="manual"))
        broken = dict(duration_seconds=True, scene_count=92, ratio="4:3", style=[], audience="x"*201,
                      audio_mode="unknown")
        self.assertEqual(resolve_brief("竹林", suggestion=broken), resolve_brief("竹林"))

    def test_dance_defaults_are_music_unless_teaching_or_explicitly_overridden(self):
        result = resolve_brief("帮我生成女孩夏天JK跳舞视频，先完成分镜和素材绑定")
        values = result["values"]
        self.assertEqual((values["audio_mode"], result["sources"]["audio_mode"]), ("music", "local"))
        self.assertIn("舞步", values["style"])
        self.assertIn("舞蹈", values["audience"])
        self.assertEqual(resolve_brief("街舞入门教程")["values"]["audio_mode"], "narration")
        self.assertEqual(resolve_brief("舞蹈表演", "保留原声")["values"]["audio_mode"], "source")
        manual = resolve_brief("双人舞，纯音乐", overrides={"audio_mode": "silent"})
        self.assertEqual((manual["values"]["audio_mode"], manual["sources"]["audio_mode"]), ("silent", "manual"))

    def test_adjusts_only_lower_priority_timing(self):
        for text, overrides, suggestion, kept, value, source in (
            ("60镜", {"duration_seconds": 5}, None, "duration_seconds", 5, "manual"),
            ("1800秒", {"scene_count": 2}, None, "scene_count", 2, "manual"),
            ("2秒", None, {"scene_count": 12}, "duration_seconds", 2, "text"),
            ("三镜", None, {"duration_seconds": 400}, "scene_count", 3, "text"),
            ("", None, {"scene_count": 1, "duration_seconds": 120}, "duration_seconds", 120, "ai"),
            ("", None, {"scene_count": 60}, "scene_count", 60, "ai"),
        ):
            with self.subTest(text=text, overrides=overrides, suggestion=suggestion):
                result = resolve_brief(text, overrides=overrides, suggestion=suggestion)
                values = result["values"]
                self.assertEqual(values[kept], value)
                self.assertEqual(result["sources"][kept], source)
                other = "scene_count" if kept == "duration_seconds" else "duration_seconds"
                self.assertEqual(result["sources"][other], "local")
                self.assertLessEqual(values["scene_count"], values["duration_seconds"])
                self.assertLessEqual(values["duration_seconds"], 60 * values["scene_count"])

    def test_rejects_bad_explicit_values_and_impossible_pairs(self):
        for text in ("0秒", "1801秒", "31分钟", "0个镜头", "六十一个分镜", "2秒5镜", "121秒两个镜头"):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "时长|镜头数"):
                resolve_brief(text)
        for manual in ({"duration_seconds": 120, "scene_count": 1}, {"duration_seconds": -1},
                       {"scene_count": True}, {"ratio": "4:3"}, {"audio_mode": "other"}):
            with self.subTest(manual=manual), self.assertRaises(ValueError):
                resolve_brief("竹林", overrides=manual)
        self.assertEqual(resolve_brief("120秒二镜")["values"]["scene_count"], 2)


if __name__ == "__main__":
    unittest.main()
