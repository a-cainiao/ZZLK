"""Small offline story library. A shared sequence drives prose, shots and bindings.

The library is intentionally finite. User-provided outlines and scripts take
precedence over it. Only the model path can write freely on arbitrary topics.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from agents.creative_intent import creative_topic
from graphs.nodes.common import load_prompt
from graphs.state import StoryboardScene
from services.asset_matching import (
    LEAD_TITLES as _LEADS, RESIDENCES as _RESIDENCE, match_names, material_text, mentioned_cards,
    named_leads, scene_mentions, visible_titles,
)
from services.studio_assets import names_of
from services.llm import render_prompt
from services.shot_design import element_catalog, infer_elements


@dataclass(frozen=True)
class Beat:
    title: str
    action: str
    end: str
    narration: str
    summary: str = ""


def _pick(text, pattern, fallback):
    match = re.search(pattern, text, re.I)
    return match[0] if match else fallback


def _element(kind, name, description):
    return dict(type=kind, name=name[:120], description=description)


_DEFAULT_TRAITS = {"role": "依据剧本确定人物外形", "scene": "按剧本保留空间布局和固定陈设",
                   "object": "按剧本保留数量、轮廓、颜色及材质"}


def _cast_from_text(text, selected, *, explicit=False):
    """Fill explicitly named gaps for the offline draft. No invented visual references."""
    cards = [dict(c) for c in selected]
    source = material_text(text)
    named = named_leads(source)
    for card in cards:
        if card["kind"] == "role":
            hints = [title for title, name in named.items() if name in names_of(card)]
            card["aliases"] = list(dict.fromkeys([*hints, *card.get("aliases", [])]))[:12]
    linked_roles = sum(c["kind"] == "role" for c in selected) if explicit else 0
    for kind, labels in (("role", visible_titles(source)), ("scene", scene_mentions(source, cards))):
        known = {n for c in cards if c["kind"] == kind for n in match_names(c)}
        for label in dict.fromkeys(labels):
            name = named.get(label, label)
            if kind == "role" and name == label and (linked_roles >= 2 or
                    linked_roles == 1 and label in ("主角", "主人公")):
                continue
            if name in known or (name == label and any(label in n or n in label for n in known)):
                continue
            cards.append(dict(kind=kind, name=name, aliases=[label] if name != label else [],
                              description=_DEFAULT_TRAITS[kind]))
            known.add(name)
    return cards


def _written_sequence(text):
    """Prefer an explicitly sequenced brief over any built-in choreography."""
    cues = r"(?:开场|开头|起初|先是|先|接着|然后|随后|接下来|再|最后|结尾|收尾|第[一二三四五六七八九十0-9]+(?:个)?(?:镜头?|幕|段))"
    actions = []
    for clause in re.split(r"[，,。；;\n]", text):
        if m := re.match(rf"^\s*{cues}[：:、\s]*(.+)", clause):
            action = m[1].strip()
            if not re.match(r"不要|不用|只用|禁止|避免|重跑|生成|修改|执行|完成分镜", action):
                actions.append(action)
    return actions if len(actions) >= 2 else []


_ACTION = re.compile(r"跳上|跳下|越过|追逐|飞向|飞过|冲向|走进|走到|走出|穿过|奔向|跑向|跑过|驶入|驶出|驶过|"
                     r"缓缓|慢慢|悄悄|出发|归来|打开|推开|捡起|拿起|坐在|站在|躺在|正在|在(?=.{2,})")


def _generic_subject(topic):
    # An event is a sentence, not the name of a scene or character.
    match = _ACTION.search(topic)
    if match and 0 < match.start() <= 16:
        return topic[:match.start()], True
    return topic if len(topic) <= 16 else "画面中心", False


def _split_script(script, count):
    """Keep imported sentences intact and distribute them in reading order."""
    lines = [s.strip(" 。\t") for s in re.split(r"[\n。！？!?]+", script) if s.strip(" 。\t")]
    if not lines:
        raise ValueError("请先填写可拆分的剧本正文")
    for i in range(count):
        start = i * len(lines) // count
        end = max(start + 1, (i + 1) * len(lines) // count)
        yield "。".join(lines[start:end])


def _select(beats, count, kind):
    """Select whole actions before writing prose. A cut must not repeat a physical event."""
    if count == 1:
        if kind == "dance":
            return [Beat("并步回旋", "舞者向右并步展开双臂，收臂转回中线，落臂并脚",
                         beats[-1].end, beats[0].narration, "由静到动，以回旋回到起始姿态")]
        return [beats[0]]
    if count <= len(beats):
        if kind == "dance" and count == 3:
            return [beats[0], beats[3], beats[-1]]
        if kind == "tea":
            # Water must enter the cup before the leaves can open.
            indexes = {2: [0, 1], 3: [0, 1, 3], 4: [0, 1, 3, 4]}.get(count)
            if indexes:
                return [beats[j] for j in indexes]
        return [beats[round(i * (len(beats) - 1) / (count - 1))] for i in range(count)]
    # Longer local drafts can hold the outcome from another angle. Never
    # reset an object's state or replay pouring, opening or other one-way events.
    result = []
    for i, beat in enumerate(beats):
        result.append(beat)
        extra = (i + 1) * count // len(beats) - i * count // len(beats) - 1
        for j in range(extra):
            movement = ("机位沿水平方向向右平移", "镜头从侧方绕回正面", "机位保持不动")[j % 3]
            result.append(Beat(beat.title + "余韵", movement, beat.end, ""))
    return result


class LocalDraft:
    def __init__(self, task):
        self.cfg = cfg = task.settings
        self._brief = task.inputs.get("brief", {})
        self.library = task.inputs.get("_assets", [])
        self.prompt = load_prompt("studio_mock")
        self.topic = topic = (creative_topic(cfg.user_request) or cfg.user_request)[:100]
        self.framing = task.framing
        text = "，".join([cfg.user_request, cfg.requirements, *task.inputs.get("_memory", []), task.plan.instruction])
        self.kind = "general"
        self.subject, event = _generic_subject(topic)
        self.place = _pick(topic, _RESIDENCE + r"|街道|窗台|阳台|江岸|码头|茶园|校园|公园|车站|厨房|海边|海面|山谷|森林|草原|田野", "")
        if self.place and not event and topic.endswith(self.place) and len(topic) <= 16:
            self.place = topic  # Keep scene qualifiers such as the time of day.
        self.setting = (self.place + "，" if self.place else "") + "光线从画面左侧照入，前景留出一片阴影"
        self.opening = f"{self.subject}位于画面右侧三分之一处"
        self.cast = []
        variables = {"topic": topic, "subject": self.subject, "event": event}
        self.concept = f"用一个连续的动作表现「{topic}」，镜头跟随{self.subject}，最后停稳" if event else f"沿着侧光观察「{topic}」，以光影变化带出空间层次"
        if re.search(r"跳舞|舞蹈|街舞|宅舞|舞者|独舞|编舞|齐舞", topic):
            self.kind = "dance"
            location = _pick(text, r"(?:学校|校园)?(?:操场|篮球场|林荫道|天台|舞蹈室|练舞室|舞台|海边|沙滩|广场|教室|走廊|草坪|公园|街头)", "林荫步道")
            season = _pick(text, r"夏日|夏天|盛夏|春日|秋天|冬日|初夏|夏季|春天|冬天", "").replace("夏天", "夏日")
            light = _pick(text, r"清晨|黄昏|傍晚|午后|日落|夜晚|夜间|夕阳", "午后")
            self.place = season + location
            self.setting = f"{season}{light}，一道斜光落在{location}中央，照亮脚下的地面"
            role = _pick(text, r"女舞者|男舞者|女孩|女生|男生|男孩|青年|舞者", "舞者")
            costume = _pick(text, r"(?:白色|黑色|蓝色|粉色|红色)?(?:连衣裙|运动服|练功服|汉服|舞裙|西装)", "")
            uniform = bool(re.search("JK", text, re.I))
            if uniform:
                top = _pick(text, r"(?:浅蓝色?|白色?|米色|粉色|黑色?)(?:短袖|长袖)?衬衫", "白色短袖衬衫")
                skirt = _pick(text, r"(?:藏青色?|蓝色|灰色|黑色|粉色|红色|格纹)(?:格纹|格子|百褶)?裙", "藏青百褶裙")
                shoes = _pick(text, r"(?:白色?|黑色?|棕色)(?:帆布鞋|运动鞋|皮鞋)", "白色帆布鞋")
                costume = f"JK 风格制服，搭配{top}、{skirt}和{shoes}"
            hair = _pick(text, r"双马尾|高马尾|短发|长发|丸子头|披肩发", "高马尾" if role in {"女孩", "女生", "女舞者"} else "")
            appearance = (hair + "的" if hair else "") + role
            self.subject = f"{appearance}身穿{costume or '浅色上衣和深色长裤，脚穿白色运动鞋'}"
            self.cast.append(_element("role", role, self.subject))
            if costume:
                self.cast.append(_element("object", "JK 风格制服" if uniform else costume, costume))
            self.opening = f"{self.subject}，站在场地中线上，双脚并拢，双臂自然下垂"
            self.concept = f"{role}从光带中央起舞，循着光影向外迈步，最后回到出发的位置"
        elif re.search(r"泡茶|冲茶|冲泡|茶叶|茶杯|沏茶|茶汤|品茶|绿茶|红茶|龙井", topic):
            self.kind = "tea"
            cup = _pick(text, r"(?:透明|白瓷|青瓷|[白青]色|陶瓷|玻璃|陶土|紫砂)*(?:茶杯|玻璃杯|瓷杯|杯子|盖碗|杯)", "透明玻璃杯")
            if cup == "杯":
                cup = "茶杯"
            leaves = _pick(text, r"(?:仅有|仅)?(?:[一二三四五六七八九十两0-9]+(?:枚|片|根|克)|一撮|一小撮|少量|几片)?(?:龙井(?:茶叶)?|绿茶|红茶|茶叶|茶芽|干茶)", "茶叶")
            variables.update(cup=cup, leaves=leaves)
            self.place = "窗边茶席"
            self.setting = f"窗边茶席上，一只{cup}放在浅木色桌面中央，窗光从左侧照来"
            self.subject = f"同一只{cup}和同一份{leaves}"
            self.opening = f"{leaves}停在空杯上方的茶则边缘"
            self.concept = f"沿着{leaves}从干燥到浸润的变化，观察{cup}里光与水色的变化"
            self.cast = [_element("object", cup, f"一只{cup}，杯口轮廓、材质与杯底厚度固定"),
                         _element("object", leaves, f"同一份{leaves}，品种、数量及叶形保持一致")]
        elif "竹林" in topic:
            self.kind = "bamboo"
            self.place = "竹林小径"
            self.setting = "清晨的竹林，一条石径从近处弯向竹林深处"
            self.opening = "竹梢挡住晨光，林间只透出一层薄雾"
            self.concept = "用风经过竹林前后的光影变化，呈现清晨由静到动再归于宁静的过程"
        elif re.search(r"城市夜景|夜景宣传|都市夜景", topic):
            self.kind = "night"
            self.place = "城市街口"
            self.setting = "蓝调时刻的城市街口，弧形道路通向远处的楼群"
            self.opening = "沿街的灯还没亮，天边留着一线蓝光"
            self.concept = "从第一盏路灯到万家灯火，跟随一条街的光线进入城市夜色"
            variables["place"] = self.place
        if self.kind == "general" and event:
            self.cast.append(_element("role" if re.search("人|孩|生|猫|狗|鸟|兔|犬|熊|狐|客|师|员", self.subject) else "object",
                                      self.subject, self.subject))
        if self.place:
            self.cast.append(_element("scene", self.place, self.setting))
        styles = [c["description"] or c["name"] for c in task.sources if c["kind"] == "style"]
        self.visual = "，".join(filter(None, (cfg.style, self.composition, *styles)))[:800] or "自然光写实，保持空间方向一致"
        directed_cast = [c for c in task.sources if c["kind"] != "style"]
        explicit = bool(task.plan.source_assets or self._brief.get("source_assets"))
        if self.kind == "general" and (directed_cast or re.search(_LEADS, text)):
            directed_cast = _cast_from_text(text, directed_cast, explicit=explicit)
        if directed_cast and (explicit or self.kind == "general"):
            self._stage(directed_cast, variables, text)
        actions = _written_sequence("，".join((cfg.user_request, cfg.requirements)))
        if actions:
            self.concept = f"{topic}，从“{actions[0][:100]}”到“{actions[-1][:100]}”"
            if self.kind not in {"dance", "ensemble", "duet"}:
                self.kind = "custom"
                self.place = ""
                self.setting = ""
                self.opening = ""
                self.cast = []
            else:
                self.opening = self.subject
            # Keep every supplied action even when fewer shots are requested.
            parts = _split_script("。".join(actions), min(cfg.scene_count, len(actions)))
            choices = [Beat(part[:12], part, part.split("。")[-1], part) for part in parts]
        else:
            choices = [Beat(*(render_prompt(value.strip(), variables) for value in row.split("|")))
                       for row in self.prompt.section(self.kind).splitlines() if row.strip()]
        self.authored = bool(actions)
        if self.kind == "general" and cfg.scene_count < 3:
            choices = choices[1:]
        self.beats = _select(choices, cfg.scene_count, "custom" if self.authored else self.kind)
        base, extra = divmod(cfg.duration_seconds, cfg.scene_count)
        self.lengths = [base + (i < extra) for i in range(cfg.scene_count)]

    def _stage(self, cards, variables, text):
        """Build a bounded local sample around the actual cast, without inventing unseen images."""
        roles = [c["name"] for c in cards if c["kind"] == "role"]
        objects = [c["name"] for c in cards if c["kind"] == "object"]
        places = [c for c in cards if c["kind"] == "scene"]
        self.cast = [dict(_element(c["kind"], c["name"], "，".join(filter(None, (c["description"], c.get("look"))))),
                          aliases=c.get("aliases", []))
                     for c in cards]
        self.place = places[0]["name"] if places else self.place or "空旷的场地"
        place_description = places[0]["description"][:100] if places else "一束斜光将空间分成明暗两侧"
        if not places:
            self.cast.append(_element("scene", self.place, place_description))
        self.setting = "，".join(filter(None, [self.place, place_description.rstrip("。")]))
        self.subject = "和".join(roles or objects) or self.place
        self.opening = f"{self.subject}位于光线的边缘"
        if roles and objects:
            self.opening += "，" + "、".join(objects) + "放在近处"
        self.kind = "ensemble"
        self.concept = f"在{self.place}，以{self.subject}为中心展开「{self.topic}」"
        if len(roles) >= 2 and re.search("打戏|对决|交锋|切磋|比武|对打|打斗", text):
            self.kind = "duet"
            self.opening = f"{roles[0]}在左，{roles[1]}在右，两人隔着几步相对而立"
            self.concept = f"{roles[0]}与{roles[1]}在{self.place}短暂交锋，错身后相互致意"
        variables.update(lead=roles[0] if roles else "", partner=roles[1] if len(roles) > 1 else "",
                         subject=self.subject, place=self.place, props="、".join(objects))

    @property
    def composition(self):
        return self.framing.direction or ("全身全景，头顶与鞋底完整入画" if self.kind == "dance" else "")

    def outline(self, brief):
        groups = []
        count = len(self.beats)
        n = min(count, 3)
        for i in range(n):
            start, end = i * count // n, (i + 1) * count // n
            block = self.beats[start:end]
            groups.append(dict(time=f"{sum(self.lengths[:start])}–{sum(self.lengths[:end])} 秒",
                               title=block[0].title if len(block) == 1 else block[0].title + "至" + block[-1].title,
                               action="，".join(b.summary or b.action for b in block
                                              if not b.title.endswith("余韵")) or block[-1].end))
            if self.authored:
                groups[-1]["title"] = "开场" if not i else "收束" if i == n - 1 else "发展"
        return render_prompt(self.prompt.section("outline"), {
            "topic": self.topic, "groups": groups, "visual": brief.get("visual_style") or self.visual,
            "sound": brief.get("sound_design") or "", "concept": brief.get("concept") or self.concept,
            "setting": self.setting, "subject": self.subject, "cast": self.kind == "dance",
        }).strip()

    def story(self, outline=None):
        if outline is not None and outline.strip() != self.outline(self._brief):
            # An imported or edited outline supersedes the example sequence.
            lines = [re.sub(r"^(?:开场|发展|收束|结尾|起承转合|\d+[.、]|\d+\s*[-–]\s*\d+\s*秒)\s*[·:：]?\s*", "", x)
                     for x in outline.splitlines() if x.strip() and not x.startswith(("《", "画面　", "声音　"))]
            return "\n".join(line.strip().rstrip("。") + "。" for line in lines if line.strip()) or outline
        return render_prompt(self.prompt.section("story"), {
            "setting": self.setting, "opening": self.opening, "beats": self.beats, "authored": self.authored,
        }).strip()

    def elements(self, script):
        if self.cast and script.strip() == self.story():
            return self.cast
        script = material_text(script)
        known = mentioned_cards(script, self.library, writing=True)
        found = [dict(_element(c["kind"], c["name"], c["description"]), aliases=c.get("aliases", []))
                 for c in known if c["kind"] != "style"]
        existing = {n for c in known if c["kind"] == "role" for n in names_of(c)}
        for title, name in named_leads(script).items():
            if name not in existing:
                found.append(dict(_element("role", name, _DEFAULT_TRAITS["role"]), aliases=[title]))
            else:
                for item in found:
                    if item["type"] == "role" and item["name"] == name and title not in item["aliases"]:
                        item["aliases"] = [title, *item["aliases"]][:12]
            existing.update([title, name])
        for kind, pattern in (("role", _LEADS + "|女孩|男孩|舞者|旅客|司机|老人|少年|青年|小猫|小狗"),
                              ("scene", "|江岸|江边|码头|竹林|林间小径|茶园|海边|操场|校园|车站|街道"),
                              ("object", "货船|渡船|小船|路灯|茶叶|茶杯|玻璃杯|白瓷杯|汽车|自行车")):
            if kind != "role":
                existing = {n for c in known if c["kind"] == kind for n in match_names(c)}
            labels = scene_mentions(script, known, pattern) if kind == "scene" else re.findall(pattern, script)
            for name in dict.fromkeys(labels):
                if kind == "role" and re.fullmatch(_LEADS, name) and name not in visible_titles(script):
                    continue
                if any(name in n or n in name for n in existing):
                    continue
                # A sentence such as “男主走到老宅门前” is a shot action, not a
                # character design or a reason to add someone to the empty set.
                found.append(_element(kind, name, _DEFAULT_TRAITS[kind]))
        return found

    def shots(self, task, old):
        cfg = self.cfg
        script = task.inputs["story_gen"]
        catalog = element_catalog(task.inputs["key_elements"])
        generated = self.kind != "custom" and script.strip() == self.story()
        imported = [] if generated else list(_split_script(script, cfg.scene_count))
        rows = []
        for i in task.indexes:
            j = i - 1
            length = old[i]["duration"] if i in old and len(task.indexes) != cfg.scene_count else self.lengths[j]
            full = bool(self.composition)
            size = ("全身全景" if self.framing.full_body or generated and self.kind == "dance" else
                    "全景" if full else "中景" if generated and self.kind == "tea" else "全景" if not j else "中景")
            camera = ("固定机位", "平行横移跟拍", "正面固定机位")[j % 3] if full else (
                "缓慢横移", "固定机位", "缓慢推进")[j % 3]
            if generated:
                beat = self.beats[j]
                start = self.beats[j - 1].end if j else self.opening
                end, action, title, narration = beat.end, beat.action, beat.title, beat.narration
                setting = self.place
                identity = f"{self.setting}。{self.subject}。"
                if self.authored and self.kind in {"ensemble", "duet"}:
                    # For authored cuts, the previous pose or whole cast must not populate an empty shot.
                    ids = infer_elements({"description": action}, catalog)
                    setting = next((e["name"] for e in catalog if e["id"] in ids and e["kind"] == "scene"), "")
                    identity = ""
                    start = action
                else:
                    ids = [e["id"] for e in catalog if any(e["name"] == a["name"] and e["kind"] == a["type"] for a in self.cast)]
            else:
                # Imported writing may be unrelated to the original project.
                action = imported[j]
                title = re.split("[，,。]", action)[0][:14]
                start, end, narration = action.split("。")[0], action.split("。")[-1], action
                ids = infer_elements({"description": action}, catalog)
                names = {(card["kind"], card["name"]) for card in mentioned_cards(action, self.library)}
                ids.extend(e["id"] for e in catalog if (e["kind"], e["name"]) in names and e["id"] not in ids)
                setting = next((e["name"] for e in catalog if e["id"] in ids and e["kind"] == "scene"), "")
                identity = ""
            layout = self.composition or size
            initial = self.setting + "。" if identity and start.startswith(self.subject) else identity
            first = f"{initial}{start}。{layout}"
            last = f"{identity}{end}。{layout}"
            desc = f"{setting + '，' if setting and setting not in action else ''}{action}。{layout}。"
            if generated and self.kind == "dance":
                desc = f"{self.place}，{self.subject}。{action}。{'' if self.authored else end + '。'}{layout}。"
            if cfg.voiceover and narration:
                narration = narration.rstrip("。")[:min(40, length * 4)].rstrip("，、") + "。"
            rows.append(StoryboardScene(
                scene_index=i, title=title, duration=length, description=desc, scene=setting,
                content_type="performance" if generated and self.kind == "dance" else "other",
                shot_type=size, camera_movement=camera, visual_action=action, element_ids=ids,
                shot_function="开场" if not j else "收束" if i == cfg.scene_count else "发展",
                first_frame_intent=first, last_frame_intent=last, motion_between_frames=action,
                ai_visual_prompt="，".join(filter(None, (first, cfg.ratio, cfg.style))),
                seedance_prompt=f"{camera}。{first}。{action}。{end}。" if generated and not self.authored else f"{camera}。{action}。{layout}。",
                dialogue_or_voiceover=narration if cfg.voiceover else "",
                sfx="现场环境声" if cfg.audio_mode == "source" else "",
                requirements=list(filter(None, (self.composition, cfg.requirements))),
                editing_note="动作落定后留一拍" if i == cfg.scene_count else "按动作方向衔接下一镜",
            ).model_dump())
        return rows
