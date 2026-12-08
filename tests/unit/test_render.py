"""Tests for notifier/render.py (the alert email's subject, HTML and text parts)."""

from __future__ import annotations

import re
from datetime import date

import pytest

from notifier import preview
from notifier.render import (
    FOOTER_PHRASE,
    build_email,
    group_by_company,
    preview_text,
    render_html,
    render_subject,
    render_text,
    summary_counts,
    tags_for,
)

DAY = date(2026, 12, 8)


def p(company, title="Software Intern", location="Toronto, ON", url="https://jobs.example/1"):
    """A posting as a dict (the renderer also takes Job objects)."""
    return {"company": company, "title": title, "location": location, "url": url}


# --- subject -------------------------------------------------------------------------------


def test_subject_top_three_companies_by_count():
    postings = [p("A"), p("B"), p("B"), p("C"), p("C"), p("C")]
    assert render_subject(postings) == "💼 6 new internships: C, B, A"


def test_subject_more_than_three_companies():
    postings = [p("A"), p("B"), p("C"), p("D")]
    assert render_subject(postings) == "💼 4 new internships: A, B, C +more"


def test_subject_singular_and_empty():
    assert render_subject([p("Shopify")]) == "💼 1 new internship: Shopify"
    assert render_subject([]) == "💼 0 new internships"


def test_companies_sorted_by_count_ties_keep_first_seen_order():
    postings = [p("Zeta"), p("Alpha"), p("Mid"), p("Mid")]
    assert list(group_by_company(postings)) == ["Mid", "Zeta", "Alpha"]


# --- tags ----------------------------------------------------------------------------------


@pytest.mark.parametrize("title, location, expected", [
    ("Software Engineering Intern", "Toronto", ["Intern"]),
    ("Data Co-op", "Toronto", ["Co-op"]),
    ("Data Coop Student", "Toronto", ["Co-op"]),
    ("Stagiaire en TI", "Montréal", ["Stage (FR)"]),
    ("Stage - développement", "Montréal", ["Stage (FR)"]),
    ("Backstage Tools Intern", "Toronto", ["Intern"]),           # "stage" must be a word
    ("ML Intern, summer 2027", "Toronto", ["Intern", "Summer 2027"]),
    ("Co-op (Winter 2027)", "Remote - Canada", ["Co-op", "Winter 2027", "Remote"]),
    ("Intern", "", ["Intern"]),
])
def test_tags(title, location, expected):
    assert tags_for(p("X", title, location)) == expected


def test_summary_counts():
    postings = [p("A", "Co-op", "Remote"), p("A", "Intern", "Toronto"), p("B", "Coop", "Ottawa")]
    assert summary_counts(postings) == (2, 2, 1)


# --- HTML ----------------------------------------------------------------------------------


def test_html_is_gmail_safe():
    body = render_html([p("A"), p("B", "Co-op", "Remote")], today=DAY)
    assert "<style" not in body.lower()
    assert "<link" not in body.lower()
    assert "class=" not in body
    assert not re.search(r"display:\s*(flex|grid)", body)
    assert 'role="presentation"' in body
    assert "max-width:600px" in body


def test_html_header_summary_cards_and_footer():
    postings = [p("Solo"), p("Big", "Co-op", "Remote"), p("Big", "Intern, Fall 2027")]
    body = render_html(postings, today=DAY)
    assert "INTERNSHIPWATCH" in body
    assert "3 new postings" in body
    assert "Tuesday, December 8, 2026" in body
    assert "2 companies · 1 co-op · 1 remote" in body
    assert body.index("Big ") < body.index("Solo ")          # most postings first
    assert "· 2 postings" in body and "· 1 posting<" in body
    assert body.count(">Apply</a>") == 3
    assert "📍 Toronto, ON" in body
    assert ">Fall 2027</span>" in body
    assert FOOTER_PHRASE in body


def test_hidden_preview_text_lists_first_four_companies():
    postings = [p(c) for c in ["A", "B", "C", "D", "E"]]
    assert preview_text(postings) == "A · B · C · D +1 more"
    body = render_html(postings, today=DAY)
    preview_div = body[body.index("<body"):body.index("<table")]
    assert "display:none" in preview_div and "A · B · C · D +1 more" in preview_div


def test_non_http_urls_are_not_linked():
    body = render_html([p("A", url="javascript:alert(1)")], today=DAY)
    assert "javascript:" not in body
    assert ">Apply</a>" not in body


def test_custom_footer_replaces_phrase():
    body = render_html([p("A")], footer_html="<b>bye</b>", today=DAY)
    assert "<b>bye</b>" in body and FOOTER_PHRASE not in body


# --- text and message ----------------------------------------------------------------------


def test_text_part_grouped_title_location_then_url():
    postings = [p("A", "One", "Toronto", "https://a/1"), p("B", "Two", "", "https://b/2"),
                p("B", "Three", "Remote", "https://b/3")]
    text = render_text(postings, today=DAY)
    assert text.index("B · 2 postings") < text.index("A · 1 posting")
    assert "One | Toronto\nhttps://a/1" in text
    assert "\nTwo\nhttps://b/2" in text                     # no " | " when location is empty
    assert "2 companies · 0 co-op · 1 remote" in text
    assert text.rstrip().endswith(FOOTER_PHRASE)


def test_build_email_headers():
    msg = build_email([p("A")], sender="me@example.com", recipients=["me@example.com"], today=DAY)
    assert msg["From"] == "InternshipWatch <me@example.com>"
    assert msg["Subject"] == "💼 1 new internship: A"
    assert [part.get_content_type() for part in msg.iter_parts()] == ["text/plain", "text/html"]


def test_preview_writes_html(tmp_path, capsys):
    out = tmp_path / "preview.html"
    preview.main(["--out", str(out), "--eml"])
    assert "max-width:600px" in out.read_text()
    assert out.with_suffix(".eml").exists()
    assert "Subject: 💼 9 new internships: Shopify, Cohere, Wealthsimple +more" in capsys.readouterr().out
