"""Deterministic brief planning. No model calls, project writes or media dispatch."""
from __future__ import annotations

import re
import unicodedata

from agents.shot_scope import unquote_commands
from services.shot_design import MAX_SHOTS


_DIGITS = {c: i for i, c in enumerate("零一二三四五六七八九")}
_DIGITS.update({"两": 2, "〇": 0})
_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000}
_NUMERAL = re.compile(r"[零〇一二两三四五六七八九十百千万]+(?=秒|分|个|镜|条|组|、|到|至|和|比|[,。;\n]|$)")


def _number(match: re.Match) -> str:
    total = digit = 0
    for char in match[0]:
        if char in _UNITS:
            total += (digit or 1) * _UNITS[char]
            digit = 0
        else:
            digit = min(100000, digit * 10 + _DIGITS[char])
    return str(total + digit)


_DURATION = re.compile(
    r"(?<![第\d.])(?:(?P<minutes>-?\d+(?:\.\d+)?)分(?:钟?半钟?|钟?(?P<seconds>\d+)秒钟?|钟)"
    r"|(?P<half>半分钟)|(?P<total>-?\d+)(?:秒钟?|s(?:ec(?:onds?)?)?(?![a-z])))", re.I)
_COUNT = re.compile(r"(?<![第\d.])(-?\d+)(?:个|条|组)?分?镜头?(?!号)"
                    r"|分?镜头?(?:总数|数量|数)(?:为|设为|改成|改为|是|:)?(-?\d+)")
_ORDINAL_NUMBER = r"[零〇一二两三四五六七八九十\d]+"
_ORDINAL = re.compile(
    rf"第\s*{_ORDINAL_NUMBER}(?:(?:、|,|和|及|到|至|[-~])第?{_ORDINAL_NUMBER})*\s*(?:个|条)?分?镜头?"
    rf"|(?:#|镜头|镜号|分镜)\s*{_ORDINAL_NUMBER}(?![\d秒分s])")
_SHOT_TIME = re.compile(r"@|(?:每|单|本|这|该|上|下|首|尾|最后|前\d+|后\d+)(?:1)?(?:个|条)?(?:分?镜头?|片段|段)|"
                        r"每个|空镜|镜头?(?:时长|长度|平均|持续|各)|"
                        r"开头|开场|结尾|片头|片尾|停留|定格|转场|停顿|前$|后$|每$|倒数$|倒计时")
_WHOLE = re.compile(r"全片|片长|总(?:长|时长|计)|成片|整(?:[部条支个]?(?:视频|片子?|影片|短片)|体)|视频时长|,总?共计?")
_NEGATIVE = re.compile(r"(?:不想|不需|不需要|不要|不做|别|不用|避免|取消|禁止)(?:再|做|用|设为|采用|使用|生成)*$")


def _timing(text: str) -> dict:
    result = {}
    # Replace numbered selections first, including ranges such as 第1、2、3镜.
    # Preserve separate numeric tokens in “镜头 1 5 秒”.
    compact = re.sub(r"(?<!\d)[ \t]+|[ \t]+(?!\d)", "", text)
    text = _ORDINAL.sub("@", _NUMERAL.sub(_number, compact))
    for m in _DURATION.finditer(text):
        before = re.split(r"[。!?！？;\n]", text[:m.start()])[-1]
        scope = _WHOLE.split(before)[-1]
        if _NEGATIVE.search(before) or _SHOT_TIME.search(scope):
            continue
        if m["minutes"]:
            seconds = round(float(m["minutes"]) * 60, 8)
            seconds += 30 if "半" in m[0] else int((m["seconds"] or "0")[:8])
            if not seconds.is_integer():
                raise ValueError("请将视频总时长设为整数秒")
            result["duration_seconds"] = int(seconds)
        else:
            result["duration_seconds"] = 30 if m["half"] else int(m["total"][:8])
    for m in _COUNT.finditer(text):
        before = text[:m.start()]
        if re.search(r"[@前后每上下同统逐]$|最后$|只给$|只重做$|剩余$|每\d+秒钟?$", before):
            continue
        if not _NEGATIVE.search(before):
            result["scene_count"] = int((m[1] or m[2])[:8])
    return result


_RATIO = re.compile(r"(?<!\d)(?:9\s*[:∶比x×]\s*16|16\s*[:∶比x×]\s*9|1\s*[:∶比x×]\s*1)(?!\d)"
                    r"|九比十六|十六比九|一比一|(?:横|竖)(?:屏|版|向(?!移动|运动|运镜)|构图|幅)|正方形|方形画幅", re.I)
_STYLE = re.compile(r"(?:新中式|国风|(?:中国)?水墨(?:晕染)?|日系|小清新|复古|港风|简约|轻松|"
                    r"胶片|电影(?:级|感)?|纪实|写实|自然|温暖|温馨|治愈|清新|极简|高级|唯美|梦幻|"
                    r"手绘|水彩|油画|定格动画|卡通|动漫|二次元|赛博朋克|未来科技|黑白|低饱和|扁平插画)+"
                    r"(?:风格|画风|风)?")
_NEXT = (r"(?:目标(?:观众|受众|用户|人群|客户)|受众|观众(?=群体|[是为:=])|面向|针对|(?:画面|视觉)?风格|画风|采用|使用|不要|不需要|无需|不用|无旁白|"
         r"只(?:要|放|用)|纯音乐|纯配乐|纯BGM|配音|旁白|"
         r"只?保留|静音|横屏|竖屏|时长|\d+秒)")
_AUDIENCE = re.compile(
    r"(?:目标(?:受众|人群|观众|用户|客户)|受众(?:群体)?|观众群体|观众(?=[是为:=])|面向|针对|"
    r"适合(?=\s*\d{1,3}\s*岁?\s*(?:[-–—~至到]|以上|以下)))\s*"
    r"(?:[:=为是]|主要是|定位为)?\s*(.+?)(?=制作|设计|拍摄|打造|的[^的]{0,12}(?:宣传片|视频|短片|广告)|" + _NEXT + r"|$)")
_AGE_GROUP = re.compile(
    r"(?:年龄段?\s*[:=为是]?\s*)?(\d{1,3}\s*岁?\s*[-–—~至到]\s*\d{1,3}\s*岁"
    r"(?:的?[^,。]{0,12}(?:人群|观众|用户|学生|女性|男性|青年|白领|家长|儿童|小朋友|年轻人))?)")
_STYLE_LABEL = re.compile(
    r"(?:视觉风格|画面风格|画风|风格)\s*(?:[:=为是]|采用|偏向?|使用|走|设为|改成|要有?)?\s*(.+?)"
    r"(?=(?:的)?" + _NEXT + r"|$)")
_FIELD = r"(?>(?:画面|视觉)?风格|画风|(?:目标)?(?:受众|观众)|旁白配音|配音|旁白|音乐|声音模式|镜头数|时长|画幅)"
_AUTO = (r"(?:都|均)?(?:(?:(?:由|让|交给)?(?:系统|智能体|导演|AI|你)(?:来|自行|自己)?(?:自动|智能)?|自动|智能)"
         r"(?:选择?|推荐|规划|决定|推断|判断|生成|设计|定|安排|确定|分配|设置|匹配|识别)|自动|auto|智能|ai|默认|不限|均可|"
         r"不指定|不限制|无要求|随意|随便|按需|未定)")
_DEFERRED = re.compile(rf"{_AUTO}|引文|和|及|统一|保持(?:一致|不变)", re.I)
_AUTO_FIELDS = re.compile(
    rf"{_FIELD}(?:[ \t]*(?:[和与及、/][ \t]*)?{_FIELD})*[ \t]*(?:[:=][ \t]*)?{_AUTO}(?=$|[\s,。;!?、/])", re.I)


def _descriptors(text: str) -> dict:
    result = {}
    for part in re.split(r"[,;，。；\n!！?？]|[、/](?=观众|" + _NEXT + r")", text):
        part = part.strip()
        style = _STYLE_LABEL.search(part)
        if style and not re.match(r"(?:的|化|宣传片|视频|短片|广告|拍摄)", style[1]):
            result["style"] = style[1].strip()
        else:
            known = _STYLE.search(part)
            if known and not _NEGATIVE.search(part[:known.start()]) and known[0] not in ("自然", "高级", "电影"):
                result["style"] = known[0].removesuffix("风格")
            elif not known:
                custom = re.search(r"(?:^|采用|走|用)([^，,。:]{1,24}?)(?:风格|画风)", part)
                if custom and not re.match(r"不要|避免|不用|保持|统一|维持|自动", part):
                    result["style"] = custom[1].strip()
        audience = _AUDIENCE.search(part) or _AGE_GROUP.fullmatch(part)
        if not audience:
            audience = re.search(r"(?:给|为)([^，,。:]{1,32}?)(?:观看|看的?|制作|拍摄|打造)", part)
        if audience and not re.search(r"第|镜头|分镜|^我$|^本地", audience[1]):
            result["audience"] = re.sub(r"观看$", "", audience[1].strip())
    # “自动” is a request for a recommendation, not a visual style or audience.
    return {key: value for key, value in result.items()
            if value and not _DEFERRED.fullmatch(re.sub(r"\s+", "", value))}


def _audio(text: str) -> str | None:
    negative = (r"(?:不需要|不想要?|不要|不加|不做|不配|不带|无需|不用|取消|没有|无|去掉|关闭|别|跳过|不(?=配音|解说|口播))"
                r"(?:再)?(?:加|添加|用|做|配|保留|生成)?(?:任何)?(?:自动|人工|男声|女声|AI)?")
    # Negation can follow the choice. Require a boundary to distinguish
    # “旁白不要，只要音乐” from “旁白不要太多” or “旁白不要音乐”.
    after = (r"(?::)?(?:也|都|暂时|先|就)*(?:不需要|不要|不用|无需|取消|关闭|去掉|不加|不做|不配|没有)"
             r"(?:了)?(?=$|[,。;!?、/]|只|仅|改为|换成)")
    voice = r"(?:人声|旁白|配音|解说|口播|画外音)"
    voices = voice + r"(?:(?:和|或|与|及|、|/)?" + voice + r")*"
    silent = r"(?:静音|无声(?:版|视频|短片|模式)?|无音轨)"
    source = r"(?:原声|原音|现场声|同期声|环境音|环境声|自然声)"
    music = r"(?:(?:背景)?音乐(?!盒|节|会|家|剧|人|学院|爱好者|粉丝)|背景乐|配乐|BGM)"
    both = rf"(?:{voices}[和与及、]{music}|{music}[和与及、]{voices})"
    text = re.sub(rf"{negative}{both}|{both}{after}", "无旁白无音乐", text, flags=re.I)

    def enabled(pattern: str) -> bool | None:
        # Keep an omitted choice distinct from a rejection. A later requirement
        # may cancel a soundtrack mentioned in the subject.
        choice = None
        for match in re.finditer(f"({negative})?{pattern}({after})?", text, re.I):
            choice = not (match[1] or match[2])
        return choice

    if enabled(silent) or re.search(r"(?:不要|不需要|没有|无需|关闭)(?:任何)?(?:声音|音频|音轨)", text):
        return "silent"
    narration, background = enabled(voices), enabled(music)
    if background and re.search(rf"(?:只|仅)(?:需要|要|有|播放|放|用|加|留|保留|使用)?(?:轻|纯)?{music}|纯{music}", text, re.I):
        return "music"
    if narration:
        return "narration"
    if enabled(source):
        return "source"
    if background:
        return "music"
    if "纯画面" in text or (narration is False and background is False):
        return "silent"
    if narration is False or background is False:
        return "source"
    return None


def extract_explicit(text: str) -> dict:
    """Extract only project-level choices. Quoted dialogue is not an instruction."""
    text = unquote_commands(unicodedata.normalize("NFKC", text))
    result = _timing(text)
    # A local edit such as “第2镜用原声” does not change the film's soundtrack.
    text = re.sub(r"@[^,。;\n]*", "", _ORDINAL.sub("@", text))
    text = _AUTO_FIELDS.sub("", text)
    text = re.sub(rf"(?:自动|智能)(?:选择|规划|推荐|决定){_FIELD}(?:[和与及、]{_FIELD})*", "", text)
    result.update(_descriptors(text))
    for m in _RATIO.finditer(text):
        if _NEGATIVE.search(text[:m.start()].rstrip()):
            continue
        item = m[0][0]
        result["ratio"] = "9:16" if item in "竖9九" else "16:9" if item in "横十" or m[0].startswith("16") else "1:1"
    # Audience interests such as “喜欢音乐的年轻观众” are not audio instructions.
    audience = result.get("audience", "")
    audio_text = text.replace(audience, "", 1) if "音乐" in audience else text
    if mode := _audio(re.sub(r"[ \t]", "", audio_text).replace("\n", ",")):
        result["audio_mode"] = mode
    return result


def _local(text: str) -> dict:
    duration, ratio = 15, "9:16"
    if re.search(r"科普|教学|教程|讲解|入门|知识", text):
        duration, ratio = 45, "16:9"
        style, audience, audio = "清晰写实，分步展示关键细节", "希望快速了解主题的初学者", "narration"
    elif re.search(r"访谈|采访|纪录片", text):
        duration, ratio = 60, "16:9"
        style, audience, audio = "自然光纪实，稳定构图", "关注真实人物与事件的观众", "source"
    elif re.search(r"跳舞|舞蹈|街舞|宅舞|舞者|独舞|编舞|齐舞|双人舞|群舞", text):
        style, audience, audio = "全身构图展现舞步，镜头随音乐节拍移动", "喜欢舞蹈表演和音乐短片的观众", "music"
    elif re.search(r"儿童|绘本|童话|亲子", text):
        duration = 30
        style, audience, audio = "温暖手绘，色彩明快", "儿童与家长", "narration"
    elif re.search(r"广告|带货|产品|新品|宣传片|推广", text):
        style, audience, audio = "简洁明亮，突出主体和细节", "关注产品亮点的潜在用户", "narration"
    elif re.search(r"美食|烹饪|探店|烘焙", text):
        style, audience, audio = "暖色近景，突出食物纹理和制作过程", "喜欢美食与烹饪的观众", "source"
    elif re.search(r"旅行|旅游|旅拍|城市漫步", text):
        duration = 30
        style, audience, audio = "实景摄影，远景与街头细节交替", "喜欢探索目的地的旅行者", "music"
    elif re.search(r"茶|竹林|山水|晨光|海浪|风光|森林|治愈|冥想|日出|日落", text):
        style, audience, audio = "自然光写实，舒缓运镜", "喜欢自然与慢生活的观众", "music"
    else:
        style, audience, audio = "自然写实，主体清晰", "移动端短视频观众", "narration"
    return dict(duration_seconds=duration, scene_count=duration // 5, ratio=ratio, style=style,
                audience=audience, audio_mode=audio)


_CHOICES = {"ratio": ("9:16", "16:9", "1:1"), "audio_mode": ("narration", "music", "source", "silent")}
_LIMITS = {"duration_seconds": 1800, "scene_count": MAX_SHOTS, "style": 400, "audience": 200}
_LABELS = {"duration_seconds": "总时长（秒）", "scene_count": "镜头数", "style": "风格", "audience": "目标受众",
           "ratio": "画幅", "audio_mode": "声音模式"}
_PRIORITY = {"manual": 3, "text": 2, "ai": 1, "local": 0}


def _validate(field: str, value) -> None:
    if field in _CHOICES:
        if value not in _CHOICES[field]:
            raise ValueError(f"{_LABELS[field]}仅支持" + "、".join(_CHOICES[field]))
    elif field in ("duration_seconds", "scene_count"):
        if type(value) is not int or not 1 <= value <= _LIMITS[field]:
            raise ValueError(f"{_LABELS[field]}须为 1 到 {_LIMITS[field]} 的整数")
    elif not isinstance(value, str) or len(value) > _LIMITS[field]:
        raise ValueError(f"{_LABELS[field]}须为不超过 {_LIMITS[field]} 字的文本")


def resolve_brief(user_request: str, requirements: str = "", overrides: dict | None = None,
                  suggestion: dict | None = None) -> dict:
    """Resolve each field independently, then reconcile pacing by priority."""
    text = user_request + "\n" + requirements
    candidates = {"manual": overrides or {}, "text": extract_explicit(text),
                  "ai": suggestion or {}, "local": _local(text)}
    values, sources = {}, {}
    for field in _LABELS:
        for source, data in candidates.items():
            value = data.get(field)
            if isinstance(value, str):
                value = value.strip()
            if value in (None, "", "auto", "自动"):
                continue
            try:
                _validate(field, value)
            except ValueError:
                if source == "ai":
                    continue
                raise
            values[field], sources[field] = value, source
            break

    duration, count = values["duration_seconds"], values["scene_count"]
    duration_rank = _PRIORITY[sources["duration_seconds"]]
    count_rank = _PRIORITY[sources["scene_count"]]
    feasible = count <= duration <= count * 60
    if not feasible and duration_rank == count_rank and duration_rank >= _PRIORITY["text"]:
        raise ValueError(f"总时长 {duration} 秒与 {count} 个镜头不匹配。每镜须为 1 到 60 秒，请调整时长或镜头数。")
    # Estimate one shot per five seconds when only one timing field was provided.
    # For two conflicting advisory values the duration is the stronger constraint.
    if not feasible or min(duration_rank, count_rank) == 0:
        if duration_rank >= count_rank:
            values["scene_count"] = min(MAX_SHOTS, max(1, (duration + 2) // 5))
            sources["scene_count"] = "local"
        else:
            values["duration_seconds"] = count * 5
            sources["duration_seconds"] = "local"
    return {"values": values, "sources": sources}
