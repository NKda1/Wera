"""15 Dec (M48): the welcome email, sent once on a new hosted account's first confirmed sign-in.

`render` builds the subject, the HTML and the plain text from what it is given — no database, no
clock — as `digest.render` does. Whether to send, and remembering that it went, is
`services/email_welcome.py`'s.

The look is `layout`'s: a heading, three short numbered steps (import a CV, set the search, approve
the shortlist), one button to the app, and a footer that says why it came.
"""

from . import layout
from .layout import FONT, FOREST, INK, INK_2, LINE, esc

SUBJECT = "Welcome to WERA"

# 19 Dec: sent once onboarding is done (the CV and the profile are in), so these are what comes next.
STEPS = (
    ("Check your shortlist", "Jobs fills as your search runs. Each one has a fit score and the reasons behind it."),
    ("Approve what fits", "You choose which jobs go ahead. WERA drafts the CV and letter for each one."),
    ("See what to learn next", "Upskills shows the skills these jobs keep asking for that your CV doesn't show yet."),
)


def _step(number: int, title: str, text: str, first: bool) -> str:
    border = "" if first else f"border-top:1px solid {LINE};"
    return (
        f'<tr><td class="line" width="36" style="{border}padding:14px 0;vertical-align:top;font-family:{FONT};'
        f'font-size:16px;line-height:1.35;font-weight:700;color:{FOREST};">{number}</td>'
        f'<td class="line" style="{border}padding:14px 0;vertical-align:top;">'
        f'<div class="ink" style="font-family:{FONT};font-size:16px;line-height:1.35;font-weight:600;color:{INK};">'
        f"{esc(title)}</div>"
        f'<div class="ink2" style="margin-top:4px;font-family:{FONT};font-size:14px;line-height:1.45;color:{INK_2};">'
        f"{esc(text)}</div></td></tr>"
    )


def render(first_name: str | None, base_url: str) -> tuple[str, str, str]:
    """(subject, html, text) for one new account."""
    base = base_url.rstrip("/")
    start_url, settings_url = f"{base}/jobs", f"{base}/settings"
    hello = f"Hi {first_name.strip()}," if first_name and first_name.strip() else "Hi,"
    intro = "Your profile is saved and your first search starts now. Here's what happens next:"
    rows = "".join(_step(i + 1, title, text, i == 0) for i, (title, text) in enumerate(STEPS))
    body = [
        layout.heading(SUBJECT),
        layout.paragraph(hello, top=16),
        layout.paragraph(intro, top=8),
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:20px;'
        f'border-top:1px solid {LINE};border-bottom:1px solid {LINE};" class="line">{rows}</table>',
        layout.button("Open your shortlist", start_url),
        layout.paragraph(
            "WERA is in beta. If something looks wrong, use Feedback in the app, or reply to this email.",
            muted=True,
            size=14,
            top=24,
        ),
    ]
    footer = (
        "You're getting this once, because you created a WERA account. Job emails are off until you turn them on in "
        + layout.link("Settings", settings_url)
        + "."
    )
    html = layout.page(
        title=SUBJECT,
        preheader="Your first search starts now: check the shortlist, approve what fits, see what to learn next.",
        logo_url=f"{base}/email/logo.png",
        body_html="\n".join(body),
        footer_html=footer,
    )
    lines = [hello, "", intro, ""]
    for i, (title, text) in enumerate(STEPS):
        lines += [f"{i + 1}. {title}", f"   {text}"]
    lines += [
        "",
        f"Open your shortlist: {start_url}",
        "",
        "WERA is in beta. If something looks wrong, use Feedback in the app, or reply to this email.",
        "",
        "--",
        f"You're getting this once, because you created a WERA account. Job emails are off until you turn them on "
        f"in Settings: {settings_url}",
    ]
    return SUBJECT, html, "\n".join(lines) + "\n"
