"""Safe Markdown rendering for AI reports.

Raw HTML stays escaped (html=False) and markdown-it's default link validator rejects
javascript:/data: targets, so model output cannot inject markup into the admin page.
"""

from __future__ import annotations

from markdown_it import MarkdownIt

_renderer = MarkdownIt("commonmark", {"html": False}).enable("table").enable("strikethrough")


def render_markdown(text: str) -> str:
    return _renderer.render(text or "")