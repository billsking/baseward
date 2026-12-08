"""Safe Markdown rendering for AI report content."""

from __future__ import annotations

from app.aireport.markdown import render_markdown


def test_renders_headings_lists_and_tables() -> None:
    html = render_markdown("# 标题\n\n- a\n- b\n\n| x | y |\n|---|---|\n| 1 | 2 |")
    assert "<h1>标题</h1>" in html
    assert "<li>a</li>" in html
    assert "<table>" in html


def test_raw_html_is_escaped() -> None:
    html = render_markdown("<img src=x onerror=alert(1)>\n\n<script>alert(1)</script>")
    assert "<img" not in html
    assert "<script" not in html
    assert "&lt;img" in html


def test_javascript_links_are_not_rendered_as_links() -> None:
    html = render_markdown("[click](javascript:alert(1))")
    assert "<a" not in html
    assert "href" not in html