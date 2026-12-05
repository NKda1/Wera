"""4 Dec (M16): the new-jobs digest, sent after a scheduled search found jobs worth a look.

`render` builds the subject, the HTML and the plain text from what it is given — no database, no
clock — so it is the same in a test as in a send. The choice of jobs, and whether to send at all,
is `services/email_digest.py`'s.

The look is `layout`'s, the auth emails' own: the top jobs as hairline-ruled rows with a square fit
badge (forest for the Jobs screen's "strong" band, mint for "good"), the CV strength score when
there is one, one button to the Jobs screen, and a way to turn the emails off.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from . import layout
from .layout import FONT, FOREST, INK, INK_2, LINE, MINT_50, esc

TOP = 5
# The Jobs screen's bands (`apps/web/lib/scoring.ts` `scoreBand`).
STRONG_BAND = 8.0


@dataclass(frozen=True)
class DigestJob:
    title: str
    company: str
    place: str
    fit: float


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _subject(total: int) -> str:
    return f"{_plural(total, 'new job')} for you on WERA"


def _badge(fit: float) -> str:
    strong = fit >= STRONG_BAND
    bg, fg, cls = (FOREST, "#ffffff", "") if strong else (MINT_50, FOREST, "bg-soft link")
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
        f'<td class="{cls}" bgcolor="{bg}" align="center" style="background-color:{bg};width:52px;padding:6px 0;'
        f'font-family:{FONT};font-size:16px;line-height:1.1;font-weight:700;color:{fg};">{fit:.1f}'
        f'<div style="font-size:10px;line-height:1.2;font-weight:600;letter-spacing:0.06em;text-transform:uppercase;">fit</div>'
        f"</td></tr></table>"
    )


def _job_row(job: DigestJob, url: str, first: bool) -> str:
    border = "" if first else f"border-top:1px solid {LINE};"
    meta = " · ".join(p for p in (job.company, job.place) if p)
    return (
        f'<tr><td class="line" style="{border}padding:16px 0;vertical-align:top;">'
        f'<a class="ink" href="{esc(url)}" target="_blank" style="font-family:{FONT};font-size:16px;line-height:1.35;'
        f'font-weight:600;color:{INK};text-decoration:none;">{esc(job.title)}</a>'
        f'<div class="ink2" style="margin-top:4px;font-family:{FONT};font-size:14px;line-height:1.45;color:{INK_2};">{esc(meta)}</div>'
        f'</td><td class="line" width="64" align="right" style="{border}padding:16px 0 16px 12px;vertical-align:top;">'
        f"{_badge(job.fit)}</td></tr>"
    )


def _strength_line(strength: Any) -> str | None:
    """'Your CV strength is 6.8 out of 10, up 0.4 on your last CV.' None without a score."""
    score = getattr(strength, "score", None) if strength is not None else None
    if score is None:
        return None
    line = f"Your CV strength is {score:.1f} out of 10"
    previous = getattr(strength, "previous_score", None)
    if previous is not None:
        change = round(score - previous, 1)
        if change > 0:
            line += f", up {change:.1f} on your last CV"
        elif change < 0:
            line += f", down {-change:.1f} on your last CV"
        else:
            line += ", the same as your last CV"
    return line + "."


def render(
    account_name: str | None,
    jobs: Sequence[DigestJob],
    strength: Any,
    base_url: str,
    *,
    total_new: int | None = None,
    off_url: str | None = None,
) -> tuple[str, str, str]:
    """(subject, html, text). `jobs` best first; the top `TOP` are shown. `total_new` is how many new
    jobs the search found worth showing (default: `len(jobs)`), for the subject and the button.
    `off_url` is the signed one-click off page (`links.off_urls`); without one the footer points at
    Settings."""
    base = base_url.rstrip("/")
    jobs_url, settings_url = f"{base}/jobs", f"{base}/settings"
    top = list(jobs)[:TOP]
    total = max(total_new if total_new is not None else len(jobs), len(top))
    subject = _subject(total)
    hello = f"Hi {account_name.strip()}," if account_name and account_name.strip() else "Hi,"
    if total == 1:
        intro = "Your scheduled search found a new job that fits your CV."
    else:
        rest = "Here they are." if len(top) == total else f"Here are the best {len(top)}."
        intro = f"Your scheduled search found {total} new jobs that fit your CV. {rest}"
    strength_line = _strength_line(strength)
    button_label = "See the new job" if total == 1 else f"See all {total} new jobs"

    rows = "".join(_job_row(j, jobs_url, i == 0) for i, j in enumerate(top))
    body = [
        layout.heading(subject),
        layout.paragraph(hello, top=16),
        layout.paragraph(intro, top=8),
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:20px;'
        f'border-top:1px solid {LINE};border-bottom:1px solid {LINE};" class="line">{rows}</table>',
    ]
    if strength_line:
        body.append(
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:24px;">'
            f'<tr><td class="bg-soft" bgcolor="{MINT_50}" style="background-color:{MINT_50};padding:14px 16px;'
            f'font-family:{FONT};font-size:14px;line-height:1.5;color:{INK};"><span class="ink">{esc(strength_line)}</span> '
            f"{layout.link('See what would raise it', f'{base}/cv')}</td></tr></table>"
        )
    body.append(layout.button(button_label, jobs_url))
    if off_url:
        footer = (
            "You're getting this because you turned on job emails in WERA. "
            + layout.link("Turn these emails off", off_url)
            + ", or change it in "
            + layout.link("Settings", settings_url)
            + "."
        )
    else:
        footer = (
            "You're getting this because you turned on job emails in WERA. "
            + layout.link("Turn these emails off", settings_url)
            + " in Settings."
        )
    html = layout.page(
        title=subject,
        preheader=f"{top[0].title} at {top[0].company}, and more from your scheduled search." if top else subject,
        logo_url=f"{base}/email/logo.png",
        body_html="\n".join(body),
        footer_html=footer,
    )

    lines = [hello, "", intro, ""]
    for j in top:
        meta = " · ".join(p for p in (j.company, j.place) if p)
        lines.append(f"- {j.title} ({j.fit:.1f} fit)")
        if meta:
            lines.append(f"  {meta}")
    lines += ["", f"{button_label}: {jobs_url}"]
    if strength_line:
        lines += ["", f"{strength_line} See what would raise it: {base}/cv"]
    lines += [
        "",
        "--",
        f"You're getting this because you turned on job emails in WERA. Turn them off: {off_url}"
        if off_url
        else f"You're getting this because you turned on job emails in WERA. Turn them off in Settings: {settings_url}",
    ]
    return subject, html, "\n".join(lines) + "\n"
