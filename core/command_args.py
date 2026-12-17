"""Helpers for recovering complete command arguments from AstrBot message text."""

import re
from collections.abc import Iterable


def command_tail(message: str | None, commands: tuple[str, ...], fallback: str = "") -> str:
    """Return everything after a command prefix, preserving spaces and mentions.

    AstrBot's regular ``str`` command parameter can contain only the first
    whitespace-delimited token when it has a default value. The original
    message remains the source of truth for commands whose arguments are prose
    or a named entity.
    """
    text = str(message or "").strip()
    for command in sorted((str(item) for item in commands if item), key=len, reverse=True):
        if text.startswith(command):
            return text[len(command):].strip()
    return str(fallback or "").strip()


def strip_mentions(value: str | None) -> str:
    """Remove platform mention markers without dropping adjacent arguments."""
    text = re.sub(
        r"\[At:[^\]]*\]|<qqbot-at-user\b[^>]*>|<@!?[^>]+>",
        " ", str(value or ""), flags=re.IGNORECASE)
    text = re.sub(r"@[^()\r\n]*\([^()\s]+\)", " ", text)
    return re.sub(r"@[^\s]+", " ", text).strip()


def parse_name_quantity(
    value: str | None,
    *,
    default: int | None = 1,
    known_names: Iterable[str] = (),
) -> tuple[str, int]:
    """Parse one name and a positive quantity without changing invalid counts.

    Accept ``名称*1``, ``名称 1``, ``名称 *1`` and multiplication/fullwidth
    star forms. Exact known names take priority, so a numeric identifier or a
    legitimate name ending in a digit stays intact. A missing count uses
    ``default`` only when one is allowed; an explicit invalid count never does.
    """
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("请提供物品名称和数量。")
    names = {str(name).strip() for name in known_names if str(name).strip()}

    def amount(text: str) -> int:
        if not re.fullmatch(r"[0-9]+", text.strip()):
            raise ValueError("数量须为正整数。")
        number = int(text.strip())
        if number < 1:
            raise ValueError("数量须为正整数。")
        return number

    def without_quantity(name: str) -> tuple[str, int]:
        if default is None:
            raise ValueError("请提供数量：名称*1 或 名称 1。")
        if re.search(r"\s", name) and name not in names:
            raise ValueError("数量格式错误，请使用 名称*1 或 名称 1。")
        return name, amount(str(default))

    if raw in names:
        return without_quantity(raw)
    separators = list(re.finditer(r"[＊*×]", raw))
    if separators:
        if len(separators) != 1:
            raise ValueError("一次只能填写一个名称和一个数量。")
        index = separators[0].start()
        name, count_text = raw[:index].strip(), raw[index + 1:].strip()
        if not name:
            raise ValueError("请提供物品名称。")
        return name, amount(count_text)
    # Known names may contain spaces or end in x/X plus digits. Match those
    # names before considering the legacy x/X multiplication spelling.
    for name in sorted(names, key=len, reverse=True):
        if raw.startswith(name) and raw[len(name):len(name) + 1].isspace():
            count_text = raw[len(name):].strip()
            if count_text[:1] in {"x", "X"}:
                count_text = count_text[1:].strip()
            return name, amount(count_text)
    # Keep historical x/X forms where the full raw value was not a known name.
    separators = list(re.finditer(r"(?<![A-Za-z])[xX](?=\s*[+-]?\d+\s*$)", raw))
    if separators:
        if len(separators) != 1:
            raise ValueError("一次只能填写一个名称和一个数量。")
        index = separators[0].start()
        name, count_text = raw[:index].strip(), raw[index + 1:].strip()
        if not name:
            raise ValueError("请提供物品名称。")
        return name, amount(count_text)
    parts = raw.rsplit(None, 1)
    if len(parts) == 2:
        name, count_text = parts
        if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", count_text):
            return name, amount(count_text)
    return without_quantity(raw)


def named_arguments(
    message: str | None,
    commands: tuple[str, ...],
    fallback: str = "",
    known_names: tuple[str, ...] | list[str] = (),
) -> list[str]:
    """Extract explicitly named values after removing platform @ markers."""
    text = command_tail(message, commands, fallback)
    text = strip_mentions(text)
    known = {str(name) for name in known_names}
    requested = [part.strip() for part in re.split(r"[,，、]+", text) if part.strip()]
    names: list[str] = []
    for name in requested:
        if name in known:
            names.append(name)
        else:
            names.extend(token for token in re.split(r"\s+", name) if token)
    return names
