"""Offline separation of video subjects, creative constraints and studio actions."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agents.creative_intent import creative_instruction, creative_topic


class CreativeIntentTests(unittest.TestCase):
    def test_subject_only_with_and_without_punctuation(self):
        for text in (
            "女孩夏天JK跳舞",
            "帮我生成女孩夏天JK跳舞视频，先完成分镜和素材绑定",
            "帮我生成女孩夏天JK跳舞视频先完成分镜和素材绑定",
            "女孩夏天JK跳舞视频完成分镜和素材绑定",
            "女孩夏天JK跳舞视频暂不生成任何图片或视频",
            "请制作一个女孩夏天JK跳舞视频 请先执行素材绑定",
            "你好！我想让你帮我生成一个女孩夏天JK跳舞的短视频 先跑完分镜与素材绑定 暂时不要生成图片",
            "女孩夏天JK跳舞视频，先完成分镜及素材绑定即可，暂不生成视频，图片测试只生成1-2张就可以",
            "先完成分镜和素材绑定；主题是女孩夏天JK跳舞。暂时不要出图",
            "我想做一个视频，主题是女孩夏天JK跳舞",
            "帮我创建一个视频：女孩夏天JK跳舞，先进行分镜设计和素材绑定",
        ):
            with self.subTest(text=text):
                self.assertEqual(creative_topic(text), "女孩夏天JK跳舞")
                self.assertEqual(creative_instruction(text), "女孩夏天JK跳舞")

    def test_only_tool_directives_return_no_creative_text(self):
        for text in (
            "", "继续", "下一步", "自动完成整片", "继续跑到参考图", "从头重跑全流程",
            "用文本模型重做大纲、剧本、分镜和素材绑定", "先把大纲和剧本做出来",
            "请先完成分镜设计和素材绑定，暂时不生成视频", "只执行选中的节点，补齐上游依赖",
            "先生成分镜脚本和参考图，再合成视频", "只给第2、3镜用首尾帧，全片其他镜头仅首帧",
            "请给第 1、2 镜生成参考帧，第三镜只用首帧", "只测试第1镜一张图", "用已有片段剪辑导出 MP4",
            "只执行参考图步骤并且不要真的调用模型", "不要生成图片和视频", "禁止调用图像和视频模型",
            "禁止生成视频、图片、参考帧", "禁止生成任何图和视频", "视频和图片都先不要生成",
            "仅检查素材绑定，不调用任何模型", "不要再调外部模型，先跑到分镜，视频暂不生成",
            "先做分镜再做素材绑定", "先完成分镜和素材绑定，后面的步骤暂时不做",
            "仅 1 张，成功后保存到项目", "请按上面的计划执行，不要生成任何真实视频",
            "生成所有参考帧，但不要生成视频", "先不要调用任何外部模型，使用本地模拟",
            "跑一下前面的所有步骤", "按之前的主题继续生成大纲和剧本", "请从主题到素材绑定完整运行",
        ):
            with self.subTest(text=text):
                self.assertEqual(creative_topic(text), "")
                self.assertEqual(creative_instruction(text), "")

    def test_shot_edits_are_content_but_never_new_titles(self):
        for text, instruction in (
            ("在第3镜增加两只小猫，第4镜灯光调亮一点", "在第3镜增加两只小猫，第4镜灯光调亮一点"),
            ("把第2镜的衣服改成白色，再生成首尾帧", "把第2镜的衣服改成白色"),
            ("第2镜改为特写然后重新生成参考帧", "第2镜改为特写"),
            ("把故事中的主人公改成一位老奶奶，不要生成参考图", "把故事中的主人公改成一位老奶奶"),
            ("只生图，不生成视频，保持之前的风格", "保持之前的风格"),
            ("风格：日系，受众：年轻人，字幕不要出现英文", "风格：日系，受众：年轻人，字幕不要出现英文"),
            ("禁止生成额外的动物，多用特写镜头", "禁止生成额外的动物，多用特写镜头"),
            ("给第一个镜头补一张参考帧，茶叶数量保持不变", "茶叶数量保持不变"),
            ("请先生成分镜和素材绑定，保持茶杯、茶叶外观一致", "保持茶杯、茶叶外观一致"),
        ):
            with self.subTest(text=text):
                self.assertEqual(creative_topic(text), "")
                self.assertEqual(creative_instruction(text), instruction)

    def test_quoted_dialogue_preserves_punctuation_and_apparent_commands(self):
        for dialogue in ("“别走，继续！请生成第3镜。”", "「不生成视频，再做一张图。」", '"Stop, pause. Go!"',
                         "『先做大纲、剧本，再做分镜？』", "‘等一下！’", "'继续，下一步！请先生成视频'",
                         "'Don't go, stay here!'"):
            with self.subTest(dialogue=dialogue):
                instruction = "第2镜旁白改为" + dialogue
                text = instruction + "，不重做参考图"
                self.assertEqual(creative_topic(text), "")
                self.assertEqual(creative_instruction(text), instruction)
        self.assertEqual(creative_topic("以“海边的夏天”为主题，制作一条15秒的视频"), "海边的夏天")
        self.assertEqual(creative_topic("制作一部《时间，去哪了？》视频"), "时间，去哪了？")

    def test_english_titles_keep_punctuation_and_numbers(self):
        for title in ("A Quiet Summer", "Agent 007", "A Girl, A Lighthouse, and the Sea", "Lost in New York!"):
            self.assertEqual(creative_topic(title), title)
            self.assertEqual(creative_instruction(title), title)

    def test_real_story_content_survives_tool_words_and_negative_constraints(self):
        for title in ("音乐盒", "生成式AI的发展", "一只猫在阳台等雨", "视频制作教程", "视频剪辑师的故事",
                      "晨光中的竹林", "做饭的熊猫", "拍卖行的一天", "一镜到底拍海边日落", "设计师的一天",
                      "你好世界", "拍照的人", "拍摄技巧", "制作咖啡的全过程", "给我的朋友"):
            self.assertEqual(creative_topic(title), title)
            self.assertEqual(creative_instruction(title), title)
        text = "做一支茶叶广告视频，首帧茶叶离杯底1毫米，不要生成多余茶叶，先生成分镜，不生成视频"
        self.assertEqual(creative_topic(text), "茶叶广告")
        self.assertEqual(creative_instruction(text), "茶叶广告，首帧茶叶离杯底1毫米，不要生成多余茶叶")
        self.assertEqual(creative_topic("帮我做一个30秒的城市夜景宣传片，设计6个镜头，先生成分镜"), "城市夜景宣传片")
        self.assertEqual(creative_topic("做一个广告片，主题是杯子，先完成分镜和素材绑定"), "杯子")
        self.assertEqual(creative_topic("关于猫咪的分镜脚本"), "猫咪")


if __name__ == "__main__":
    unittest.main()
