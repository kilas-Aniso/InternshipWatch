"""Write a preview of the alert email from sample postings; nothing is sent.

    python -m notifier.preview                    # writes email_preview.html
    python -m notifier.preview --out /tmp/x.html  # somewhere else
    python -m notifier.preview --eml              # also writes the full .eml

Open the HTML file in a browser. The subject and the plain-text part are
printed to the terminal.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from notifier.render import build_email
from scraper.base import Job

SAMPLE_SENDER = "alerts@example.com"


def _job(n: int, company: str, title: str, location: str) -> Job:
    return Job(job_id=f"sample-{n}", title=title, company=company, location=location,
               url=f"https://example.com/jobs/{n}?ref=internshipwatch&src=email",
               source="sample")


SAMPLE_POSTINGS: list[Job] = [
    _job(1, "Shopify", "Software Engineering Intern (Winter 2027)", "Toronto, ON"),
    _job(2, "Wealthsimple", "Data Science Co-op, Summer 2027", "Remote - Canada"),
    _job(3, "Shopify", "Dev Degree Intern - Backend", "Remote (Canada)"),
    _job(4, "Cohere", "Machine Learning Intern", "Toronto, ON / Remote"),
    _job(5, "Ubisoft", "Stagiaire en programmation - Hiver 2027", "Montréal, QC"),
    _job(6, "Shopify", "Production Engineering Intern, Fall 2027", "Ottawa, ON"),
    _job(7, "RBC", "Technology Co-op Student - Winter 2027 (4 months)", "Toronto, ON"),
    _job(8, "Cohere", "Applied ML Co-op", "Remote"),
    _job(9, "Mercury & Co <Labs>", "Intern \"Full-stack\" <Platform>", ""),
]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m notifier.preview")
    parser.add_argument("--out", type=Path, default=Path("email_preview.html"))
    parser.add_argument("--eml", action="store_true", help="also write the full message as .eml")
    args = parser.parse_args(argv)

    msg = build_email(SAMPLE_POSTINGS, sender=SAMPLE_SENDER, recipients=[SAMPLE_SENDER])
    args.out.write_text(msg.get_body(preferencelist=("html",)).get_content(), encoding="utf-8")
    if args.eml:
        args.out.with_suffix(".eml").write_bytes(bytes(msg))

    print(f"Subject: {msg['Subject']}")
    print(f"From:    {msg['From']}")
    print(f"HTML:    {args.out.resolve()}")
    print()
    print(msg.get_body(preferencelist=("plain",)).get_content())


if __name__ == "__main__":
    main()
