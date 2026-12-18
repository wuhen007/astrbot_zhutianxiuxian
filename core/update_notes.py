"""Read-only player-facing release announcements and recent update summaries."""

from __future__ import annotations

import subprocess
import re
import math
from pathlib import Path
from typing import Any

MAX_ENTRIES = 10
MAX_ANNOUNCEMENT_RECORDS = 20
ARCHIVE_PAGE_SIZE = 4
ANNOUNCEMENT_FALLBACK = "【更新公告】暂时没有可查看的版本公告，稍后再来看看。"
_RELEASE_HEADING = re.compile(
    r"^##\s+(?P<version>v?\d+(?:\.\d+){1,3}(?:[-+][\w.-]+)?|未发布|Unreleased)"
    r"(?:\s*[-–—]\s*(?P<date>\d{4}-\d{2}-\d{2}))?\s*$",
    re.IGNORECASE,
)


def _plain_markdown(text: str) -> str:
    """Keep player announcements readable and remove development-only wording."""
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", str(text or ""))
    text = text.replace("`", "")
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text).strip()
    text = text.replace("QQ 官方机器人填入式按钮", "便捷操作按钮")
    text = text.replace("QQ官方机器人填入式按钮", "便捷操作按钮")
    text = text.replace("QQ 官方填入式按钮", "便捷操作按钮")
    text = text.replace("QQ官方填入式按钮", "便捷操作按钮")
    text = text.replace(
        "QQ 官方机器人按钮改为点击后填入指令，由玩家确认发送；补齐菜单、选项和确认/取消按钮的指令映射，并遵守按钮文案长度限制。",
        "增加快捷操作按钮，点击后可将操作填入输入框，确认后即可发送。",
    )
    text = text.replace("QQ 官方机器人", "机器人")
    text = text.replace("QQ官方机器人", "机器人")
    text = text.replace("原版", "对应玩法规则")
    internal_markers = (
        "回归检查", "回归覆盖", "指令常量", "模块绑定", "未定义按钮检查函数", "移植",
        "issue #", "Issue #", "代码实现", "字段映射", "pytest", "API 调用",
        "模块", "名称错误", "数据库结构", "事务回滚", "存档 schema",
    )
    if any(marker in text for marker in internal_markers):
        return ""
    return text


def parse_releases(markdown: str) -> list[dict[str, Any]]:
    """Parse release chapters, preserving source order and all section content."""
    releases: list[dict[str, Any]] = []
    release: dict[str, Any] | None = None
    section: dict[str, Any] | None = None
    for raw_line in str(markdown or "").splitlines():
        line = raw_line.strip()
        heading = _RELEASE_HEADING.fullmatch(line)
        if heading:
            release = {
                "version": heading.group("version"),
                "date": heading.group("date") or "",
                "sections": [],
            }
            releases.append(release)
            section = None
            continue
        if release is None or not line or line == "---":
            continue
        if line.startswith("## "):
            release = None
            section = None
            continue
        if line.startswith("### "):
            section = {"title": _plain_markdown(line[4:]), "items": []}
            release["sections"].append(section)
            continue
        if section is None:
            section = {"title": "更新内容", "items": []}
            release["sections"].append(section)
        bullet = re.match(r"^[-*+]\s+(.*)$", line)
        text = _plain_markdown(bullet.group(1) if bullet else line)
        if not text:
            continue
        if not bullet and raw_line[:1].isspace() and section["items"]:
            section["items"][-1] += " " + text
        else:
            section["items"].append(text)
    return [item for item in releases if any(section["items"] for section in item["sections"])]


def read_releases(repo_dir: Path) -> list[dict[str, Any]]:
    """Load the installed release history on each request, without a stale cache."""
    try:
        markdown = (Path(repo_dir) / "CHANGELOG.md").read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError, TypeError, ValueError):
        return []
    return parse_releases(markdown)


def _release_page(releases: Any, page: Any = 1) -> tuple[list[dict[str, Any]], int]:
    items = [item for item in releases if isinstance(item, dict) and item.get("version")
             and isinstance(item.get("sections"), list)] if isinstance(releases, list) else []
    try:
        index = max(1, int(page))
    except (TypeError, ValueError, OverflowError):
        index = 1
    return items, min(index, max(1, len(items)))


def _release_label(release: dict[str, Any]) -> str:
    label = str(release.get("version") or "")
    date = str(release.get("date") or "")
    return f"{label} · {date}" if date else label


def format_release_announcement(releases: Any, page: Any = 1) -> str:
    items, selected = _release_page(releases, page)
    if not items:
        return ANNOUNCEMENT_FALLBACK
    release = items[selected - 1]
    lines = [f"【更新公告 · {_release_label(release)}】"]
    for section in release["sections"]:
        lines.extend(("", str(section.get("title") or "更新内容")))
        lines.extend(f"· {line}" for line in section.get("items", []) if str(line).strip())
    lines.extend(("", f"第 {selected}/{len(items)} 页 · #更新公告 页码 可查看历史公告。"))
    return "\n".join(lines)


def _release_summary(release: dict[str, Any], limit: int = 2) -> list[str]:
    summary = []
    for section in release.get("sections", []):
        if not isinstance(section, dict):
            continue
        for item in section.get("items", []):
            text = str(item or "").strip()
            if text:
                summary.append(text)
                if len(summary) >= limit:
                    return summary
    return summary


def _archive_page(releases: Any, page: Any = 1) -> tuple[list[dict[str, Any]], int, int]:
    items, _ = _release_page(releases)
    total_pages = max(1, math.ceil(len(items) / ARCHIVE_PAGE_SIZE))
    try:
        selected = max(1, int(page))
    except (TypeError, ValueError, OverflowError):
        selected = 1
    selected = min(selected, total_pages)
    return items, selected, total_pages


def format_release_index(releases: Any, page: Any = 1) -> str:
    items, selected, total_pages = _archive_page(releases, page)
    if not items:
        return ANNOUNCEMENT_FALLBACK
    start = (selected - 1) * ARCHIVE_PAGE_SIZE
    visible = items[start:start + ARCHIVE_PAGE_SIZE]
    lines = [f"【更新公告目录 · 第 {selected}/{total_pages} 页】", ""]
    for offset, release in enumerate(visible, start + 1):
        lines.append(f"{offset}. {_release_label(release)}")
        lines.extend(f"  · {text}" for text in _release_summary(release, limit=1))
    lines.extend(("", "发送 #更新公告 查看最近 20 条更新记录。"))
    return "\n".join(lines)


def format_release_history(releases: Any, limit: int = MAX_ENTRIES) -> str:
    items, _selected = _release_page(releases)
    if not items:
        return ANNOUNCEMENT_FALLBACK
    try:
        count = min(MAX_ENTRIES, max(1, int(limit)))
    except (TypeError, ValueError, OverflowError):
        count = MAX_ENTRIES
    lines = ["【版本记录】"]
    for release in items[:count]:
        lines.extend(("", _release_label(release)))
        titles = [str(section.get("title") or "更新内容") for section in release["sections"]]
        lines.append("· " + "、".join(titles))
    lines.extend(("", "发送 #更新公告 页码 查看这一版本的详细变化。"))
    return "\n".join(lines)


def format_recent_release_updates(
    releases: Any, limit: int = MAX_ANNOUNCEMENT_RECORDS,
) -> str:
    """Format the newest player-facing changelog entries across all releases."""
    items, _selected = _release_page(releases)
    try:
        count = min(MAX_ANNOUNCEMENT_RECORDS, max(1, int(limit)))
    except (TypeError, ValueError, OverflowError):
        count = MAX_ANNOUNCEMENT_RECORDS
    lines: list[str] = [f"【更新公告·最近 {count} 条】"]
    current_release = ""
    shown = 0
    for release in items:
        label = _release_label(release)
        for section in release.get("sections", []):
            if not isinstance(section, dict):
                continue
            title = str(section.get("title") or "更新内容").strip()
            for item in section.get("items", []):
                text = str(item or "").strip()
                if not text:
                    continue
                if shown >= count:
                    break
                if label != current_release:
                    lines.extend(("", f"【{label}】"))
                    current_release = label
                lines.append(f"· {title}：{text}" if title != "更新内容" else f"· {text}")
                shown += 1
            if shown >= count:
                break
        if shown >= count:
            break
    if not shown:
        return ANNOUNCEMENT_FALLBACK
    lines[0] = f"【更新公告·最近 {shown} 条】"
    return "\n".join(lines)


def recent_announcement_data(
    releases: Any, limit: int = MAX_ANNOUNCEMENT_RECORDS,
) -> dict[str, Any]:
    """Build the image context for the newest player-facing changelog entries."""
    items, _selected = _release_page(releases)
    try:
        count = min(MAX_ANNOUNCEMENT_RECORDS, max(1, int(limit)))
    except (TypeError, ValueError, OverflowError):
        count = MAX_ANNOUNCEMENT_RECORDS

    chapters: list[dict[str, Any]] = []
    remaining = count
    for release in items:
        sections = []
        for section in release.get("sections", []):
            if not isinstance(section, dict) or remaining <= 0:
                continue
            values = [str(value or "").strip() for value in section.get("items", [])
                      if str(value or "").strip()]
            selected = values[:remaining]
            if selected:
                sections.append({"title": str(section.get("title") or "更新内容"),
                                 "items": selected})
                remaining -= len(selected)
        if sections:
            chapters.append({"label": _release_label(release), "sections": sections})
        if remaining <= 0:
            break

    actual_count = count - remaining
    return {
        "title": "诸天修仙 · 更新公告",
        "sub": f"最近 {actual_count} 条玩法调整与修复记录",
        "archive": False,
        "html_archive": False,
        "recent_updates": True,
        "update_count": actual_count,
        "directory": [],
        "chapters": chapters,
        "page": 1,
        "total_pages": 1,
        "total_releases": len(chapters),
        "fallback": ANNOUNCEMENT_FALLBACK,
        "footer": f"最近 {actual_count} 条更新记录",
    }


def announcement_data(
    releases: Any, page: Any = 1, *, archive: bool = False, html_archive: bool = False,
) -> dict[str, Any]:
    """Return context for a paged archive image or one complete version announcement.

    For ``archive=True``, page selects a four-version overview image page. The
    local HTML archive sets ``html_archive=True`` and includes every version.
    For ``archive=False``, page selects one full version chapter (1 is newest).
    """
    items, _ = _release_page(releases)
    chapters: list[dict[str, Any]] = []
    directory: list[dict[str, Any]] = []
    if archive:
        _items, selected_page, total_pages = _archive_page(items, page)
        start = (selected_page - 1) * ARCHIVE_PAGE_SIZE
        visible = items if html_archive else items[start:start + ARCHIVE_PAGE_SIZE]
        for index, release in enumerate(visible, 1 if html_archive else start + 1):
            chapters.append({
                **release, "page": index, "anchor": f"release-{index}",
                "label": _release_label(release), "summary": _release_summary(release),
                "selected": index == 1,
            })
        directory = [
            {"page": index, "label": f"第 {index}/{total_pages} 页"}
            for index in range(1, total_pages + 1)
        ]
        sub = f"共 {len(items)} 个版本 · 第 {selected_page}/{total_pages} 页"
        selected = selected_page
    else:
        items, selected = _release_page(items, page)
        current = items[selected - 1] if items else None
        if current:
            chapters.append({**current, "page": selected,
                             "anchor": f"release-{selected}",
                             "label": _release_label(current),
                             "selected": True})
        directory = [
            {"page": index, "label": _release_label(release)}
            for index, release in enumerate(items, 1)
        ]
        sub = _release_label(current) if current else "公告暂未发布"
        total_pages = len(items)
    return {
        "title": "诸天修仙 · 更新归档" if archive else "诸天修仙 · 更新公告",
        "sub": sub,
        "archive": archive,
        "html_archive": html_archive,
        "directory": directory,
        "chapters": chapters,
        "page": selected,
        "total_pages": total_pages,
        "total_releases": len(items),
        "fallback": ANNOUNCEMENT_FALLBACK,
        "footer": ("发送 #更新公告 查看最近 20 条更新记录" if archive
                   else "发送 #更新公告 查看最近 20 条更新记录"),
    }


def build_announcement_html(releases: Any, page: Any = 1, *, archive: bool = True) -> str:
    """Render a self-contained HTML page with the same data used by the images."""
    from jinja2 import Environment, FileSystemLoader, select_autoescape

    template_dir = Path(__file__).resolve().parents[1] / "templates"
    environment = Environment(loader=FileSystemLoader(str(template_dir)),
                              autoescape=select_autoescape(["html"]))
    context = announcement_data(releases, page, archive=archive, html_archive=archive)
    return environment.get_template("updates.html").render(**context, panel_width=840)


def write_announcement_page(repo_dir: Path, out_dir: Path, page: Any = 1) -> Path | None:
    """Write/refresh the complete local HTML archive; no web server is started."""
    releases = read_releases(repo_dir)
    if not releases:
        return None
    try:
        html = build_announcement_html(releases, page)
        directory = Path(out_dir)
        directory.mkdir(parents=True, exist_ok=True)
        output = directory / "announcements.html"
        output.write_text(html, encoding="utf-8")
        return output
    except (OSError, ValueError):
        return None


def read_commits(repo_dir: Path, limit: int = MAX_ENTRIES) -> list[dict[str, str]]:
    count = min(MAX_ENTRIES, max(1, int(limit)))
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_dir), "log", f"-{count}", "--date=short",
             "--pretty=format:%ad%x09%s"],
            check=True, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=5,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return []

    entries = []
    for line in result.stdout.splitlines():
        date, separator, subject = line.partition("\t")
        if separator and subject.strip():
            entries.append({"date": date.strip(), "subject": subject.strip()})
    return entries[:count]


def format_updates(commits: Any) -> str:
    entries = [
        item for item in commits[:MAX_ENTRIES]
        if isinstance(item, dict) and str(item.get("subject") or "").strip()
    ] if isinstance(commits, list) else []
    if not entries:
        return "【修仙更新】暂时读不到更新记录（仓库缺少 git 信息）。"

    lines = [f"【修仙更新·最近 {len(entries)} 条】"]
    last_date = ""
    for item in entries:
        date = str(item.get("date") or "").strip()
        if date and date != last_date:
            lines.extend(("", date))
            last_date = date
        lines.append(f"· {str(item['subject']).strip()}")
    return "\n".join(lines)
