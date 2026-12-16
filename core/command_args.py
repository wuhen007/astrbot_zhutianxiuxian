"""Helpers for recovering complete command arguments from AstrBot message text."""

import re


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


def named_arguments(
    message: str | None,
    commands: tuple[str, ...],
    fallback: str = "",
    known_names: tuple[str, ...] | list[str] = (),
) -> list[str]:
    """Extract explicitly named values after removing platform @ markers."""
    text = command_tail(message, commands, fallback)
    text = re.sub(
        r"\[At:[^\]]*\]|<qqbot-at-user\b[^>]*>|<@!?[^>]+>",
        " ", text, flags=re.IGNORECASE)
    text = re.sub(r"@[^()\r\n]*\([^()\s]+\)", " ", text)
    text = re.sub(r"@[^\s]+", " ", text)
    known = {str(name) for name in known_names}
    requested = [part.strip() for part in re.split(r"[,，、]+", text) if part.strip()]
    names: list[str] = []
    for name in requested:
        if name in known:
            names.append(name)
        else:
            names.extend(token for token in re.split(r"\s+", name) if token)
    return names
