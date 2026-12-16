"""Recognize numbered shots without interpreting quoted dialogue as commands."""
import re


def unquote_commands(text: str) -> str:
    return re.sub(r'“[^”]*”|「[^」]*」|『[^』]*』|"[^"]*"|‘[^’]*’', "引文", text)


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
    return re.sub(r"[零一二两三四五六七八九十]+(?=个|镜|分镜|秒|分钟|张|、|到|至|和|$)", number, compact)


def scene_indexes(text: str) -> list[int]:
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


def target_clauses(message: str):
    """Split on unquoted separators that begin another explicitly numbered change."""
    separators = re.finditer(r'“[^”]*”|「[^」]*」|『[^』]*』|"[^"]*"|‘[^’]*’|[；;\n]|[，,。](?=\s*(?:再|然后)?(?:将|把)?(?:第|镜头|分镜|镜号|#))', message)
    start = 0
    for m in separators:
        if m[0][0] in "；;，,。\n":
            yield message[start:m.start()]
            start = m.end()
    yield message[start:]
