"""Tests for the rich-response sanitizer (``sidecar/rich_text.py``).

The sanitizer is the ONE gate untrusted AI-site HTML passes before it is
stored (``chapters.summary_html``), exported (EPUB XHTML / PDF) or rendered
(in-app reader). These tests pin the security whitelist (no attributes beyond
safe ``a[href]``, dangerous containers dropped WITH their content) and the
XHTML output guarantees (balanced lowercase tags, ``<br />`` voids, escaped
text) that keep EPUB chapters valid XML.
"""

from __future__ import annotations

import re

import pytest

from rich_text import sanitize_rich_html

_VOID_OR_ALLOWED = re.compile(
    r"^$|^(<[^>]+>)*$"  # non-empty and made only of tags is checked loosely below
)


def assert_balanced(fragment: str) -> None:
    """Every opened non-void tag is closed exactly once, in nesting order."""
    stack: list[str] = []
    for match in re.finditer(r"<(/?)([a-z]+)[^>]*?(/?)>", fragment):
        closing, tag, self_closed = match.group(1), match.group(2), match.group(3)
        if tag in ("br", "hr") or self_closed:
            continue
        if closing:
            assert stack, f"stray </{tag}> in {fragment!r}"
            assert stack.pop() == tag, f"mismatched close </{tag}> in {fragment!r}"
        else:
            stack.append(tag)
    assert not stack, f"unclosed tags {stack} in {fragment!r}"


# ---------------------------------------------------------------------------
# Content whitelist
# ---------------------------------------------------------------------------


def test_empty_and_whitespace_input_yields_empty():
    assert sanitize_rich_html("") == ""
    assert sanitize_rich_html("   \n  ") == ""
    assert sanitize_rich_html(None) == ""


def test_basic_formatting_survives():
    out = sanitize_rich_html("<p>Hello <strong>world</strong> &amp; friends</p>")
    assert out == "<p>Hello <strong>world</strong> &amp; friends</p>"
    assert_balanced(out)


def test_headings_lists_and_tables_survive():
    out = sanitize_rich_html(
        "<h3>Plot</h3><ul><li>One</li><li>Two</li></ul>"
        "<table><tr><th>A</th><td>1</td></tr></table>"
    )
    assert "<h3>Plot</h3>" in out
    assert "<ul><li>One</li><li>Two</li></ul>" in out
    assert "<table><tr><th>A</th><td>1</td></tr></table>" in out
    assert_balanced(out)


def test_attributes_are_stripped():
    out = sanitize_rich_html('<p onclick="evil()" class="x" id="y">click</p>')
    assert out == "<p>click</p>"


def test_safe_href_survives_unsafe_href_is_dropped():
    ok = sanitize_rich_html('<a href="https://example.com/x?a=1&amp;b=2">link</a>')
    assert ok == '<a href="https://example.com/x?a=1&amp;b=2">link</a>'
    js = sanitize_rich_html('<a href="javascript:evil()">bad</a>')
    assert "javascript" not in js
    assert "<a>bad</a>" == js
    data_attr = sanitize_rich_html('<a href="data:text/html,evil()">bad</a>')
    assert "data:" not in data_attr


def test_dangerous_containers_are_dropped_with_content():
    for raw in (
        "<script>alert(1)</script><p>after</p>",
        "<style>body{}*</style><p>after</p>",
        "<iframe src=\"https://evil\"></iframe><p>after</p>",
        "<svg><circle r='4'/></svg><p>after</p>",
        "<img src=x onerror=alert(1)><p>after</p>",
        "<button onclick='evil'>Push</button><p>after</p>",
        "<object data='evil'></object><p>after</p>",
    ):
        out = sanitize_rich_html(raw)
        assert out == "<p>after</p>", f"{raw!r} => {out!r}"


def test_event_handlers_never_survive_anywhere():
    out = sanitize_rich_html('<div onmouseover="evil()"><span onblur="x()">t</span></div>')
    assert "onmouseover" not in out and "onblur" not in out
    assert "t" in out  # text content survives the unwrap


# ---------------------------------------------------------------------------
# XHTML output guarantees
# ---------------------------------------------------------------------------


def test_void_elements_are_self_closed():
    out = sanitize_rich_html("line one<br>line two<hr>")
    assert "<br />" in out and "<hr />" in out
    assert_balanced(out)


def test_output_is_always_balanced_for_sloppy_sources():
    for raw in (
        "<p>unclosed <b>bold",
        "<p>one<p>two",
        "<h2>Title<h3>Sub",
        "<div><span>deep</div>",
        "<table><tr><td>a<td>b<tr><td>c",
        "<ul><li>a<ol><li>nested</li></ul>",
        "<em>stray</div></em>",
    ):
        assert_balanced(sanitize_rich_html(raw))


def test_nested_p_auto_closes():
    assert sanitize_rich_html("<p>one<p>two") == "<p>one</p><p>two</p>"


def test_nested_heading_auto_closes():
    assert sanitize_rich_html("<h2>Title<h3>Sub") == "<h2>Title</h2><h3>Sub</h3>"


def test_top_level_inline_text_is_wrapped_into_paragraphs():
    out = sanitize_rich_html("bare <b>text</b> and more<hr/>tail")
    assert out == "<p>bare <b>text</b> and more</p><hr /><p>tail</p>"
    assert_balanced(out)


def test_whitespace_between_blocks_does_not_become_paragraphs():
    out = sanitize_rich_html("<p>A</p>\n  <p>B</p>")
    assert out == "<p>A</p><p>B</p>"


def test_space_between_inline_tags_survives():
    out = sanitize_rich_html("<p><strong>a</strong> <em>b</em></p>")
    assert out == "<p><strong>a</strong> <em>b</em></p>"


def test_space_between_inline_tags_survives_inside_headings():
    """ChatGPT renders headings with per-word spans/bolds — the whitespace
    text nodes between them must survive (the 'Chapter3' bug)."""
    out = sanitize_rich_html("<h4><strong>Chapter</strong> <strong>3</strong></h4>")
    assert out == "<h4><strong>Chapter</strong> <strong>3</strong></h4>"
    out = sanitize_rich_html("<h3><span>The</span> <span>Silent City</span></h3>")
    assert out == "<h3><span>The</span> <span>Silent City</span></h3>"


def test_space_between_inline_tags_survives_inside_list_items_and_cells():
    out = sanitize_rich_html("<li><strong>Key</strong> <em>value</em></li>")
    assert out == "<li><strong>Key</strong> <em>value</em></li>"
    out = sanitize_rich_html("<td><b>Alice</b> <i>protagonist</i></td>")
    assert out == "<td><b>Alice</b> <i>protagonist</i></td>"


def test_whitespace_between_blocks_inside_a_container_still_dropped():
    """The fix must not turn inter-block noise ('</p> <p>' gaps inside a li)
    into word spaces."""
    out = sanitize_rich_html("<li><p>A</p>\n  <p>B</p></li>")
    assert out == "<li><p>A</p><p>B</p></li>"


def test_pre_keeps_whitespace():
    out = sanitize_rich_html("<pre>  keep   spaces  </pre>")
    assert out == "<pre>  keep   spaces  </pre>"


def test_entities_are_decoded_and_reescaped():
    out = sanitize_rich_html("<p>a &lt; b &amp; c</p>")
    assert out == "<p>a &lt; b &amp; c</p>"


def test_uppercase_tags_are_normalized():
    assert sanitize_rich_html('<P CLASS="x">upper</P>') == "<p>upper</p>"


def test_comments_are_dropped():
    assert sanitize_rich_html("<p>a<!-- hidden -->b</p>") == "<p>ab</p>"


def test_unknown_tags_are_unwrapped_children_kept():
    out = sanitize_rich_html("<custom-tag><p>inside</p></custom-tag>")
    assert out == "<p>inside</p>"


def test_output_cap_is_enforced():
    out = sanitize_rich_html("<p>" + "x" * 500_000 + "</p>")
    assert len(out) <= 200_000


@pytest.mark.parametrize(
    "fragment",
    [
        "<h3>Chapter</h3><ul><li>One</li><li>Two <em>k</em></li></ul>",
        "<p><strong>a</strong> <em>b</em> <code>x=1</code></p>",
        "<blockquote><p>quoted</p></blockquote>",
        "<table><tr><th>A</th></tr><tr><td>1</td></tr></table>",
        "<div><span>deep</span><blockquote>q</blockquote></div>",
        "<p>Para with <a href=\"https://x.com?q=1&amp;r=2\">query link</a>.</p>",
    ],
)
def test_representative_chat_fragments_stay_balanced(fragment):
    out = sanitize_rich_html(fragment)
    assert out  # never collapses a real fragment to ""
    assert_balanced(out)
