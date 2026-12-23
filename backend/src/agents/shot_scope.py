"""Recognize numbered shots without interpreting quoted dialogue as commands."""
import re


# A numbered canvas step and a numbered shot may appear in the same sentence.
# Keep the explicit unit when parsing the former, e.g. 第 2 镜的第 10、11 步.
_NUMBER = r"第?\d+(?![\d秒镜张段]|个?分镜)"
_JOIN = r"(?:、|和|与|及|,|，|至|(?:执行|运行|跑)?到|[-~～–—])"
STEP_GROUP = re.compile(
    rf"(?:步骤|节点|环节){_NUMBER}(?:{_JOIN}{_NUMBER})*(?:步)?"
    rf"|{_NUMBER}(?:步?{_JOIN}{_NUMBER})*(?:个步骤|个节点|个环节|步骤|步|节点|环节)"
)


QUOTED = re.compile(r'“[^”]*”|「[^」]*」|『[^』]*』|"[^"]*"|‘[^’]*’')


def unquote_commands(text: str) -> str:
    return QUOTED.sub("引文", text)


def normalize(text: str) -> str:
    digits = {c: i for i, c in enumerate("零一二三四五六七八九")}
    digits["两"] = 2

    def number(match: re.Match) -> str:
        raw = match.group()
        if "十" in raw:
            left, _, right = raw.partition("十")
            return str(digits.get(left, 1) * 10 + digits.get(right, 0))
        return "".join(str(digits[c]) for c in raw)

    compact = re.sub(r"\s+", "", unquote_commands(text))
    return re.sub(r"[零一二两三四五六七八九十]+(?=个|镜|分镜|秒|分钟|张|、|到|至|和|步|节点|环节|轮|段候选|段素材短片|$)", number, compact)


def scene_indexes(text: str) -> list[int]:
    text = STEP_GROUP.sub(" ", text)
    text = re.sub(r"第\d+(?:\.\d+)?秒", "", text)
    selected = set()
    for m in re.finditer(r"(?:第|镜头|分镜|镜号|#)(\d{1,4}(?:(?:、|,|，|和|及|到|至|[-~])第?\d{1,4})*)(?![\d秒])", text):
        parts = re.split(r"([、,，和及到至~\-])第?", m[1])
        previous = int(parts[0])
        selected.add(previous)
        for op, value in zip(parts[1::2], parts[2::2]):
            current = int(value)
            selected.add(current)
            if op in "到至~-":
                selected.update(range(min(previous, current), max(previous, current)))
            previous = current
    return sorted(selected)


def scoped_memory(notes, metadata, ids):
    """Project-level work receives every note, isolated shot work only its own and shared notes."""
    selected = set(ids or [])
    return [note for note in notes if not selected or 0 in selected or
            not (scope := metadata.get(note, {}).get("scene_indexes")) or selected.intersection(scope)]


def target_clauses(message: str):
    """Split on unquoted separators that begin another explicitly numbered change."""
    separators = re.finditer(QUOTED.pattern + r'|[；;\n]|[，,。](?=\s*(?:再|然后)?(?:将|把)?(?:第|镜头|分镜|镜号|#))', message)
    start = 0
    for m in separators:
        if m[0][0] in "；;，,。\n":
            yield message[start:m.start()]
            start = m.end()
    yield message[start:]
