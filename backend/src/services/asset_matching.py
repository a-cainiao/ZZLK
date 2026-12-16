"""Deterministic casting. Only confirmed cards and named aliases can supply images."""
from __future__ import annotations

from collections import defaultdict
import re

from services.studio_assets import (
    MAX_BOUND_REFERENCES, binding, identity_key, names_of, shots_for,
)


LEAD_TITLES = r"男主角?|女主角?|主角|主人公"
_TITLE_NAMES = {"男主", "男主角", "女主", "女主角", "主角", "主人公"}
_HOME = re.compile(r"(?:的|(?:经常|长期|平时)?(?:居住|住|常住)的)(?:家|老宅|房子|住宅|住所|居所|卧室|书房|公寓|小院)|家(?!人|族|乡|庭)")
_ABSENT = re.compile(r"(?:暂时|暂|先)?(?:不|未|没|没有|不用|无需|不要)(?:再|要)?(?:入画|出镜|出现|上场|出场|在场|露面|在家|在镜头中)")
_EXCLUDED = re.compile(r"(?:不出现|不使用|不需要|不要|不含|移除|去掉|排除|不用)(?:再)?(?:让|加入|添加|使用|出现)?$")
# A title alone is not evidence of identity when the script also supplies a name.
_SURNAME = "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕张孔曹严华金魏陶姜谢邹柏苏潘葛范彭鲁韦马苗方顾孟黄萧尹姚邵汪江钟宋唐慕楚董杜白夏林徐季傅叶程陆乔柳安易温段黎简刘罗胡郭梁高"
_PERSON_NAME = rf"[{_SURNAME}][\u4e00-\u9fff]{{1,2}}?"
RESIDENCES = (rf"(?:{LEAD_TITLES}|他|她|{_PERSON_NAME})的家(?!人|族|乡|庭)|"
              r"老宅|故居|住宅|居所|住所|小院|庭院|木屋|竹屋|房子|书房|卧室|客厅|公寓|宅院|院落|院子")
_NAMED_LEAD = re.compile(
    rf"({LEAD_TITLES})\s*((?:名叫|名为|叫|[：:])\s*[\u4e00-\u9fff]{{2,4}}?|{_PERSON_NAME})"
    r"(?=与|和|在|、|，|。|,|\.|；|：|\s|走|回到|来到|住在|推开|看见|$)"
)


def material_text(text: str) -> str:
    """Normalize mentions for lookup only. Keep different owners and their rooms distinct."""
    text = re.sub("男女主角?", "男主角和女主角", text)
    text = re.sub(r"(?:经常|长期|平时)?(?:居住|常住|住)的(?:房子|住宅|住所|居所)", "的家", text)
    text = re.sub(rf"(?:{LEAD_TITLES})({_PERSON_NAME}的家)(?!人|族|乡|庭)", r"\1", text)
    return re.sub(rf"({LEAD_TITLES})(?:的?家(?!人|族|乡|庭)|的(?:房子|住宅|住所|居所))",
                  lambda m: {"男主角": "男主", "女主角": "女主", "主人公": "主角"}.get(m[1], m[1]) + "的家", text)


def match_names(card: dict) -> set[str]:
    names = names_of(card)
    return {material_text(n) for n in names} if card["kind"] == "scene" else names


def scene_mentions(text, cards, extra=""):
    """A named view of an existing set (e.g. 老宅的庭院) needs no second set card."""
    views = defaultdict(set)
    for card in cards:
        if card["kind"] == "scene":
            for ref in card.get("references", []):
                for view in re.findall(RESIDENCES, ref["view"]):
                    views[view].update(match_names(card))
    for m in re.finditer(RESIDENCES + extra, text):
        prefix = text[max(0, m.start() - 71):m.start()].removesuffix("的").casefold()
        if not prefix.endswith(tuple(views.get(m[0], ()))):
            yield m[0]


def named_leads(text: str) -> dict[str, str]:
    result = {}
    for title, raw in _NAMED_LEAD.findall(text):
        name = re.sub(r"^(?:名叫|名为|叫|[：:])\s*", "", raw)
        result.setdefault(title, name)
    return result


def _visible(text: str, match: re.Match, *, person=True) -> bool:
    return not ((person and _HOME.match(text, match.end())) or _ABSENT.match(text, match.end()) or
                _EXCLUDED.search(text[max(0, match.start() - 10):match.start()]))


def visible_titles(text: str) -> list[str]:
    """A title in '男主的家' describes a place, not somebody in the shot."""
    return [m[0] for m in re.finditer(LEAD_TITLES, text) if _visible(text, m)]


def visible_name(name: str, text: str) -> bool:
    return any(_visible(text, m) for m in re.finditer(re.escape(name), text))


def title_keys(name: str) -> set[str]:
    value = identity_key(name)
    # Normalize role labels, never guess an identity from a person's gender or appearance.
    synonyms = {"男主": "男主角", "女主": "女主角", "主角": "主人公"}
    for short, long in synonyms.items():
        if value in {short, long}:
            return {short, long}
    return {value}


def candidates(element: dict, cards: list[dict]) -> list[dict]:
    keys = {key for name in match_names(element) for key in title_keys(name)}
    if element["kind"] == "role" and keys - _TITLE_NAMES:
        keys -= _TITLE_NAMES
    return [c for c in cards if c["kind"] == element["kind"] and keys.intersection(match_names(c))]


def _specified_look(options, text):
    """Only associate wardrobe explicitly attached to this person, especially in a two-shot."""
    text = identity_key(text)
    matches = []
    for card in options:
        if not card.get("look"):
            continue
        look = re.escape(identity_key(card["look"]))
        labels = {n for name in names_of(card) for n in title_keys(name)}
        who = "(?:" + "|".join(re.escape(n) for n in labels) + ")"
        if re.search(rf"{who}\s*(?:身穿|穿着?|身着|换上|换成|改穿|披着|一身|的|·)?\s*{look}|{look}的?\s*{who}", text):
            matches.append(card)
    return matches if len(matches) == 1 else []


def mentioned_cards(text, cards, *, ambiguous=None, include_drafts=False, writing=False):
    """Use the longest unambiguous name at each mention, in reading order."""
    text = material_text(identity_key(text))
    named = named_leads(text)
    tokens = defaultdict(dict)
    for c in cards:
        if c["locked"] or include_drafts:
            for name in match_names(c):
                for token in title_keys(name):
                    if len(token) > 1 and token in text:
                        tokens[token][c.get("id") or c["character_id"]] = c
    if not tokens:
        return []
    # Consume whole role labels even if only the shorter "主角" exists in the library.
    words = set(tokens) | {"男主角", "女主角"}
    pattern = "|".join(re.escape(word) for word in sorted(words, key=lambda w: (-len(w), w)))
    unique = {}
    undecided = {}
    evaluated = set()
    for match in re.finditer(pattern, text):
        visible = tuple(k for k, c in tokens[match[0]].items() if _visible(text, match, person=c["kind"] == "role"))
        if not visible or (match[0], visible) in evaluated or title_keys(match[0]).intersection(named):
            continue
        # Look matching scans the script. Repeated names in a novel need only one scan.
        evaluated.add((match[0], visible))
        options = [tokens[match[0]][k] for k in visible]
        if len(options) > 1:
            specified = _specified_look(options, text)
            if not specified:
                # Writers can know a character's name without being given any of
                # the conflicting outfits, card IDs or reference images.
                person = options[0].get("character_id")
                if writing and person and all(c.get("character_id") == person for c in options):
                    unique[person] = dict(kind="role", character_id=person, name=options[0]["name"],
                                          aliases=list(dict.fromkeys(a for c in options for a in c.get("aliases", [])))[:12],
                                          description="", match_mode="auto", locked=True)
                else:
                    undecided[match[0]] = set(visible)
                continue
            options = specified
        card = options[0]
        key = (writing and card.get("character_id")) or card.get("id") or card["character_id"]
        unique.setdefault(key, card)
    if ambiguous is not None:
        ambiguous.extend(name for name, options in undecided.items() if options.isdisjoint(unique))
    return list(unique.values())


def suggest_links(text: str, cards: list[dict]) -> dict:
    """Local matching for chat and the canvas. Only IDs, never file paths, leave the matcher."""
    ambiguous = []
    matched = mentioned_cards(text, cards, ambiguous=ambiguous)
    notes = []
    if ambiguous:
        notes.append("有多个版本，请手动选择" + "、".join(ambiguous))
    text = material_text(text)
    named = named_leads(text)
    requested = [named.get(title, title) for title in visible_titles(text)] + list(scene_mentions(text, matched))
    known = {n for card in matched for n in match_names(card)}
    missing = [name for name in dict.fromkeys(requested)
               if not title_keys(name).intersection(known.union(ambiguous))]
    if missing:
        notes.append("没有可直接使用的锁定素材 · " + "、".join(missing))
    if not matched and not notes:
        notes.append("没有匹配的锁定素材。请填写名称或别名，也可以手工连线。")
    if len(matched) > 16:
        notes.append("匹配超过 16 项，请缩小范围。")
        matched = []
    return {"card_ids": [c["id"] for c in matched], "notes": notes}


def shot_context(shot):
    # Adjacent fields must not turn "女主穿青衫" + "沈舟离开" into "青衫 沈舟".
    return "。".join(str(shot.get(k, "")) for k in ("shot_type", "scene", "description", "visual_action",
                                                    "first_frame_intent", "last_frame_intent"))


def _choice(element, options, forced, preferred, text):
    priority = [c for c in options if c["id"] in forced]
    auto = [c for c in options if c.get("match_mode") == "auto"]
    eligible = priority or [c for c in auto if c["id"] in preferred] or auto
    direct = [c for c in eligible if identity_key(c["name"]) == identity_key(element["name"])]
    eligible = direct or eligible
    if len(eligible) > 1 and not priority:
        return _specified_look(eligible, text) or eligible
    return eligible


def preferred_assets(outputs: dict) -> list[str]:
    brief = outputs.get("brief", {})
    return brief.get("source_assets") or brief.get("preferred_assets", [])


_INTERIOR = re.compile(r"室内|屋内|屋里|宅内|房内|房间|内景|内饰|厅内|大堂|客厅|书房|卧室|厨房|餐厅")
_ROOM = re.compile(r"大堂|客厅|书房|卧室|厨房|餐厅")
_EXTERIOR = re.compile(r"室外|屋外|户外|宅外|外景|外立面|外观|门前|门外|门口|院外|街边")
_COURT = re.compile(r"院内|庭院|院子|院中|前院|后院|院里|中庭")


def references_for(card: dict, text: str) -> list[dict]:
    """Select complementary views without changing the saved card or the image order."""
    refs = card["references"]
    if len(refs) < 2:
        return refs
    if card["kind"] == "role" and any("三视图" in r["view"] for r in refs):
        # A sheet already shows the full body from three sides. Keep separate
        # close-ups when the shot calls for them, plus any custom references.
        def relevant(view):
            if "三视图" in view:
                return True
            if re.fullmatch(r"(?:正面|[左右]?侧面|背面)(?:全身)?", view):
                return False
            if view in {"脸部特写", "面部特写", "正脸特写"}:
                return bool(re.search("特写|近景|面部|脸部|眼神|表情", text))
            return True
        return [r for r in refs if relevant(r["view"])]
    if card["kind"] == "scene":
        hints = (_INTERIOR, _EXTERIOR, _COURT)
        wanted = [p for p in hints if p.search(text)]
        if wanted:
            matched = [r for r in refs if any(p.search(r["view"]) for p in wanted)]
            rooms = set(_ROOM.findall(text))
            if rooms and any(rooms.intersection(_ROOM.findall(r["view"])) for r in matched):
                matched = [r for r in matched if not _INTERIOR.search(r["view"])
                           or rooms.intersection(_ROOM.findall(r["view"]))]
            if matched:
                return matched
    return refs


def match_shot(elements, cards, index, count, preferred=(), *, shot_text=""):
    """A forced assignment wins over library search. Ties never pick the first card."""
    confirmed = [c for c in cards if c["locked"]]
    forced = {c["id"]: c for c in confirmed if index in shots_for(c, count)}
    selected = {k: binding(c) for k, c in forced.items()}
    unresolved, problems = [], []
    for element in elements:
        choices = _choice(element, candidates(element, confirmed), forced, preferred, shot_text)
        if len(choices) == 1:
            card = choices[0]
            if card["id"] not in selected:
                selected[card["id"]] = binding(card)
            selected[card["id"]]["element_ids"].append(element["id"])
        else:
            if choices:
                problems.append(f"「{element['name']}」匹配到多张素材卡，请在素材库指定本镜使用的版本")
            fallback = {k: element[k] for k in ("name", "kind", "id", "description") if k in element}
            unresolved.append(dict(**fallback, version=1, look_id="", references=[], element_ids=[element["id"]]))
    roles = [a["character_id"] for a in selected.values() if a.get("character_id")]
    if len(roles) != len(set(roles)):
        problems.append("同一角色出现多个造型，请指定本镜使用的版本")
    for asset in selected.values():
        # Manual shot assignments keep the user's complete reference selection.
        if asset["id"] not in forced:
            asset["references"] = references_for(asset, shot_text)
    keys = {r["key"] for a in selected.values() for r in a["references"]}
    if len(keys) > MAX_BOUND_REFERENCES:
        problems.append(f"基准图超过 {MAX_BOUND_REFERENCES} 张，请减少参考视角")
    order = {"role": 0, "scene": 1, "object": 2, "style": 3}
    return sorted(selected.values(), key=lambda c: order[c["kind"]]) + unresolved, problems


def reference_advice(kind, refs):
    views = " ".join(r.get("view", "") for r in refs)
    if kind == "role":
        if "三视图" in views:
            return []
        return [v for v in ["正面", "侧面", "背面"] if v not in views]
    if refs:
        return []
    return ["空间全景"] if kind == "scene" else ["基准图"]


def asset_plan(state, catalog, shots):
    """Proposed drafts live in the extracted material, without duplicating persistent cards."""
    if not state["valid"].get("key_elements"):
        return []
    cards = state.get("assets", [])
    preferred = preferred_assets(state["outputs"])
    by_id = {c["id"]: c for c in cards}
    contexts = {s["scene_index"]: shot_context(s) for s in state["outputs"].get("storyboard", [])}
    uses = defaultdict(list)
    for shot in shots:
        for e in shot["elements"]:
            uses[e].append(shot["scene_index"])
    result = []
    for element in catalog:
        matching = candidates(element, cards)
        ids = uses[element["id"]]
        conflicts, resolved, text_only = [], [], []
        for index in ids or [0]:
            forced = {c["id"] for c in matching if index in shots_for(c, state["settings"]["scene_count"])}
            options = _choice(element, [c for c in matching if c["locked"]], forced, preferred, contexts.get(index, ""))
            if len(options) > 1:
                conflicts.append(index)
            elif options:
                resolved.append(options[0]["id"])
            else:
                text_only.append(index)
        active = list(dict.fromkeys(resolved))
        # Combining angles across outfits would falsely report a complete turnaround.
        advice = list(dict.fromkeys(view for k in active or [None]
                      for view in reference_advice(element["kind"], by_id[k]["references"] if k else [])))
        status = ("conflict" if conflicts else "missing" if not matching else "draft" if not active else
                  "text" if text_only or any(not by_id[k]["references"] for k in active) else "ready")
        result.append({
            "element_id": element["id"], "name": element["name"], "kind": element["kind"],
            "status": status, "scene_indexes": ids, "card_ids": [c["id"] for c in matching],
            "matched_ids": active, "conflicts": [i for i in conflicts if i],
            "suggested_views": advice,
        })
    return result
