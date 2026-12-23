"""Separate creative material from studio commands without interpreting dialogue.

These helpers prepare text for creative tools only. Planning and execution policy
must still see the complete original request, including opt-outs.
"""
from __future__ import annotations

import re


_QUOTED = re.compile(
    r'''“[^”]*”|「[^」]*」|『[^』]*』|‘[^’]*’|"[^"]*"|《[^》]*》|'''
    r"(?<![a-zA-Z0-9])'(?:[^']|(?<=[a-zA-Z])'(?=[a-zA-Z]))*'(?![a-zA-Z0-9])")
_QUOTE_ID = re.compile(r"\ufdd0(\d+)\ufdd1")
_NUM = r"[零〇一二两三四五六七八九十百千\d]+"
_SHOTS = rf"(?:第|镜头|分镜|#){_NUM}(?:(?:、|,|，|和|及|至|到|[-~])第?{_NUM})*(?:个|条)?(?:分?镜头?)?"
_COUNT = rf"{_NUM}(?:(?:、|到|至|[-~]){_NUM})*(?:个|条|张|段|次|步|支|部|轮)?"

# Classify a command only when all of its words concern execution. For example,
# “不生成视频” is an opt-out, while “不要生成多余的茶叶” constrains the image.
_TASK = re.compile(
    r"主题策划|故事大纲|完整剧本|故事脚本|剧本|大纲|脚本|文案|要素提取|提取要素|关键要素|关键元素|"
    r"分镜设计|分镜脚本|镜头设计|故事板|分镜稿|分镜|镜头素材|素材绑定|绑定素材|素材匹配|匹配素材|"
    r"素材库|素材|基准图|参考图片|参考帧|参考图|关键帧|首尾帧|首帧|尾帧|"
    r"视频片段|视频生成|图生视频|片段质检|质检|人工审片|审片|旁白配音|配音|旁白|试听|定版|验收|字幕对齐|字幕|"
    r"剪辑时间线|时间线|剪辑清单|剪辑|成片合成|成片|整片|交付归档|归档|短视频|视频|图片|图像|图|短片|影片|"
    r"音频|语音合成|语音|片段|原片|MP4|步骤|节点|环节|阶段|画布|选区|任务|全流程|完整流程|流程|"
    r"工作流|计划|依赖|工具|(?:文本|文字|大)?模型|接口|API|LLM|Agent|智能体|生图|出图|生视频|导出|重跑|重试|"
    r"重做|重绘|重拍|补拍|调试|测试|继续|执行|运行|下一步|暂停|停止|确认|镜头?|要素|上游|下游", re.I)
_SCOPE = re.compile(rf"{_SHOTS}|{_COUNT}")
_VIDEO_SETTING = re.compile(
    r"(?:doubao-)?seedance[-.]?2[.-]0(?:-(?:fast|mini))?(?:-\d{6})?|"
    r"mini|fast|标准版|快速版|经济试镜|日常制作|精品制作|480p|720p|1080p|4k", re.I)
_VIDEO_BUDGET = re.compile(
    r"(?:本次|本轮|全片|整个)?(?:视频生成|视频|模型)?(?:预算|最多花|限额)(?:上限)?"
    r"(?:控制在|不超过|不高于|不超|为|是|在|[:：])?[¥￥]?\d+(?:\.\d+)?元?(?:以内|以下)?")
_CONTROL = re.compile(
    r"前面|前期|后面|上面|整个|最终|当前|已选中|选中|所选|已有|现有|缺失|缺少|缺的|剩余|剩下|其他|其它|其余|"
    r"本轮|本次|这次|首次|从头到尾|从头|一起|全部|所有|整片|全片|整体|完整|之前|之后|最后|"
    r"优先|先行|然后|接着|接下来|接续|随后|同时|以及|或者|但是|并且|并行|依次|依赖|"
    r"单独|仅仅|只要|只用|先不|暂时|暂不|现在|不要|不用|不能|不做|禁止|无需|避免|"
    r"不需要|不允许|不许|取消|跳过|不再|暂缓|没有|真实|真的|真正|实际|本地|外部|远程|模拟|付费|任何|最多|批量|"
    r"直接|自动|自主|手动|重新|再次|按照|按需|建议|默认|已完成|已生成|补全|补齐|覆盖|复用|"
    r"调用|制作|创建|生成|完成|做到|跑到|到达|停在|停下|为止|结束|设计|规划|提取|绑定|"
    r"修改|调整|更新|输出|交付|保存|预览|检查|整合|合成|导入|上传|导出|验证|开始|开启|启用|关闭|"
    r"重配|补做|重生|观看|查看|看|一份|切换|采用|使用|设置|选择|只做|仅做|可以|即可|就好|就行|"
    r"进行|预留|成功|项目|主题|注意|直到|需要|一律|做完|跑完|出来|但|"
    r"一下|请|麻烦|帮我|给我|让我|我要|我想|我的|谢谢|好的|没问题|可以了|OK|"
    r"[的先再从把用到前后第和与及或并也且了就只仅仍还都不别做跑补改给为在将按对这一各每个条张段步次部支全好吧啊呢哦呀写调来是要我完律]"
    r"|[、+=/→&:：\-~]+", re.I)
_CONTINUE = re.compile(rf"(?:好(?:的)?|可以|确认|谢谢|开始吧|继续吧|下一步|自动完成|全部重来|接着来|往下跑|"
                       rf"(?:使用|采用|只用)?本地模拟|"
                       rf"(?:暂时|暂|先)?(?:不|不要|禁止|别)(?:再)?(?:生成|制作|调用)|"
                       rf"按你的设计来|(?:只|仅)?{_NUM}张|(?:成功后)?保存到项目|(?:只|仅)?跑{_SHOTS})")
_CONSTRAINT = re.compile(
    rf"(?:(?:在|把|将|给|对|改动)?{_SHOTS}|第{_NUM}(?:秒|段|幕)|这(?:一)?镜|上(?:一)?镜|下(?:一)?镜|"
    r"(?:请|只)?(?:(?:把|将)(?=.{0,40}(?:镜|改|换|调|替|删))|修改|改为|改成|换成|调整|保持|保留|增加|减少|去掉|删除|替换|清空|重写|优化|"
    r"不改|不要|不生成|无需|避免|禁止|别|要求|风格|画风|画幅|比例|时长|总时长|镜头数|目标(?:受众|观众|人群)|受众|面向|针对|"
    r"首尾帧|首帧|尾帧|字幕|旁白|台词|配音|音效|运镜|光线|构图|景别|背景音乐|纯音乐|纯配乐|纯BGM|"
    r"无旁白|无配音|静音|原声|只用|只留|使用|采用|多用|配上|成片配|开头|结尾|开场|最后|画面要求))", re.I)
_FORMAT = re.compile(
    rf"^(?:约?\s*(?:{_NUM}(?:\.\d+)?(?:分钟?半?|秒钟?|s\b)|半分钟|{_NUM}(?:个|条)?分?镜头?(?!到底))"
    r"|横屏|竖屏|横版|竖版|正方形|(?:9[:：]16|16[:：]9|1[:：]1))\s*(?:的)?\s*", re.I)
_POLITE = re.compile(r"^(?:(?:你好(?=$|请|帮|麻烦)|麻烦你?|请你?|能否|可以|能不能|我想要?|我要|我?希望你|让你|需要你|"
                     r"想要|先?(?:帮我|帮忙|给我(?!的))|为我|一下)\s*)+")
_REQUEST = re.compile(
    r"^(?:生成(?!式)|创作|制作|创建|拍摄|设计(?!师)|拍(?!卖|照)|做(?!饭|菜|梦|家务)|来(?=一?[个条部支段篇])|写(?!作|意|实))"
    r"(?:一下)?\s*(?:一?\s*[个条部支段篇]\s*)?(?:关于|有关|讲述)?\s*")
_TOPIC_LABEL = re.compile(
    r"^(?:(?:视频|短片|创作)?(?:主题|题材|标题|内容)(?:是|为|叫|改为|改成|(?=[\s:：]))|"
    r"(?:短?视频|短片)(?=[：:])|关于)\s*[:：]?\s*")
_TRIM = " \t\r\n，,。；;！!？?、:："
_SPLIT = re.compile(r"(?<!\d)[,，]|[,，](?!\d)|[。；;！!？?\n]+")
_TRANSITION = re.compile(
    r"(?=(?<=视频|短片)(?:完成|跑到|执行|生成|做|分镜)|"
    r"然后|接着|之后|再给|随后|并且|并(?=完|生|执|制|补|跑)|"
    r"(?:本次|这次|本轮|暂时|暂|先|只|仅|再|请|禁止|避免|别|不需要|不要|不用|不)"
    r"(?:先|再|做|要|给|不|调用|生成|执行|制作|设计|运行|完成|出图|生图|真实|跑|重跑|补|到|绑定|测试|启用)|"
    r"(?:主题|内容)[：:是为]|的(?:分镜设计|分镜脚本|素材绑定))")


def _workflow(part: str) -> bool:
    compact = re.sub(r"\s+", "", part)
    if not compact or _CONTINUE.fullmatch(compact) or _VIDEO_BUDGET.fullmatch(compact):
        return True
    # Strip a specification only when the entire clause is an operational
    # instruction. A subject such as "MINI 汽车" and quoted dialogue survive.
    if _VIDEO_SETTING.search(compact):
        compact = re.sub(r"清晰度|分辨率|[升降](?:级)?[到为至]|调到|改成|换成|试一下|试试|试生成|设为", "", compact)
        compact = _VIDEO_SETTING.sub("视频", compact)
    scoped = _SCOPE.sub("", compact.lower().replace("mp4", "视频").replace("一下", ""))
    if not _TASK.search(scoped):
        return False
    return not _CONTROL.sub("", _TASK.sub("", scoped))


def _strip_workflow(part: str) -> str:
    """Handle unpunctuated tails such as “竹林视频先做分镜暂不生图”."""
    if _workflow(part):
        return ""
    if not _TASK.search(part):
        return part
    for transition in _TRANSITION.finditer(part):
        i = transition.start()
        if not i:
            continue
        left, right = part[:i].strip(), part[i:].strip()
        if _workflow(right):
            return left
        if re.match(r"(?:主题|内容)[：:是为]", right) and _workflow(left):
            return right
    return part


def _parts(text: str):
    quoted = []

    def hide(m: re.Match) -> str:
        quoted.append(m[0])
        return f"\ufdd0{len(quoted) - 1}\ufdd1"

    masked = _QUOTED.sub(hide, text.replace("\ufdd0", "").replace("\ufdd1", ""))
    for part in _SPLIT.split(masked):
        part = part.strip(_TRIM)
        request = _POLITE.sub("", part)
        if request != part:
            request = re.sub(r"^一[个条部支段篇]\s*", "", request)
        clean = _strip_workflow(request).strip(_TRIM)
        if not clean:
            continue
        clean = _TOPIC_LABEL.sub("", clean)
        # Without a request marker, a leading verb can be the subject itself
        # (“制作咖啡的全过程”, “拍摄技巧”).
        if not _CONSTRAINT.match(clean) and (
            request != part or re.search(r"^生成|^创建|视频|短片|宣传片|广告|纪录片|一[个条部支段篇]|关于|有关", clean)
        ):
            clean = _REQUEST.sub("", clean)
            clean = _TOPIC_LABEL.sub("", clean)
        clean = re.sub(r"^以(.+?)为(?:主题|题材)的?(?:制作|生成|拍摄)?(?:一[段条支个部])?(?:短?视频|短片)?$", r"\1", clean)
        clean = re.sub(r"(?:的)?(?:短?视频|短片)(?:吧|就好|即可)?$", "", clean).strip(_TRIM)
        if clean and clean not in ("注意", "请注意") and not _workflow(clean):
            yield _QUOTE_ID.sub(lambda m: quoted[int(m[1])], clean)


def _english_title(text: str) -> bool:
    # Do not split an English title at its commas or turn “Agent 007” into a tool.
    return text.isascii() and bool(re.search(r"[a-zA-Z]{2,}", text)) and text.strip().lower() != "mp4"


def creative_topic(text: str) -> str:
    """Return a short subject, or an empty string to keep the existing title."""
    if _english_title(text):
        title = text.strip()
        return title[1:-1] if _QUOTED.fullmatch(title) else title
    for part in _parts(text):
        while candidate := _FORMAT.match(part):
            part = part[candidate.end():]
        part = re.sub(rf"的{_NUM}(?:秒|分钟)$", "", part)
        if not part or part in {"广告片", "宣传片", "纪录片", "广告", "故事"}:
            continue
        if (_CONSTRAINT.match(re.sub(r"\s+", "", part)) or _workflow(part)
                or re.search(r"保持不变|保持一致|始终只有|必须保持", part)):
            continue
        return part[1:-1] if _QUOTED.fullmatch(part) else part
    return ""


def creative_instruction(text: str) -> str:
    """Retain meaningful scene edits, dialogue, subject and creative constraints."""
    if _english_title(text):
        return text.strip()
    return "，".join(_parts(text))
