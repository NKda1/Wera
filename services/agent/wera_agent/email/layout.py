"""4 Dec (M16): the one look every WERA email has — the auth emails Supabase sends and the digest.

Email HTML is its own medium: tables for layout, every style inline (Gmail drops most of `<head>`),
a fixed 600 px column that shrinks on a phone, and a button that is a coloured table cell, so it
survives Outlook. The look is the app's (`apps/web/app/globals.css`): flat, square corners, hairline
borders, no shadows, forest green for the one thing to do.

**Dark mode.** Clients that honour `prefers-color-scheme` get the dark overrides in `<style>`; the
ones that invert colours on their own (Gmail apps, Outlook) invert solid backgrounds, which is why
every text sits on a cell with its own `bgcolor` and nothing is white text on a transparent cell.

Text is escaped here (`esc`); a caller passing HTML (`body_html`, `footer_html`) builds it with the
helpers below, so a job title with `<` in it stays text. Go template tags (`{{ .SiteURL }}`) pass
through `esc` untouched, which is what lets `auth_templates` render Supabase's templates with this.
"""

from html import escape

# globals.css
FOREST = "#007a3f"
FOREST_STRONG = "#004524"
MINT = "#d4e6da"
MINT_50 = "#e9f2ec"
PAGE = "#f6f8f7"
INK = "#0e1a14"
INK_2 = "#56665c"
LINE = "#e1e7e3"
SURFACE = "#ffffff"
FONT = "'Instrument Sans', -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"

TAGLINE = "Your master CV finds the roles, you approve the shortlist, WERA drafts the pack."

# Dark overrides, for the clients that read them (Apple Mail, iOS, some Outlook.com).
_STYLE = f"""
  body {{ margin: 0; padding: 0; -webkit-text-size-adjust: 100%; }}
  a {{ color: {FOREST}; }}
  @media (max-width: 620px) {{
    .w-card {{ width: 100% !important; }}
    .px {{ padding-left: 24px !important; padding-right: 24px !important; }}
  }}
  @media (prefers-color-scheme: dark) {{
    .bg-page {{ background-color: #0b120e !important; }}
    .bg-card {{ background-color: #121c16 !important; border-color: #25332b !important; }}
    .bg-soft {{ background-color: #17271e !important; }}
    .ink {{ color: #e8efea !important; }}
    .ink2 {{ color: #a3b3a9 !important; }}
    .line {{ border-color: #25332b !important; }}
    .link {{ color: #7cc49b !important; }}
  }}
"""


def esc(text: object) -> str:
    """Text for HTML. Leaves `{{ .Go }}` template tags as they are (braces and dots aren't escaped)."""
    return escape(str(text), quote=True)


def paragraph(text: str, *, muted: bool = False, size: int = 16, top: int = 0) -> str:
    colour, cls = (INK_2, "ink2") if muted else (INK, "ink")
    return (
        f'<p class="{cls}" style="margin:{top}px 0 0 0;font-family:{FONT};font-size:{size}px;'
        f'line-height:1.55;color:{colour};">{esc(text)}</p>'
    )


def heading(text: str) -> str:
    return (
        f'<h1 class="ink" style="margin:0;font-family:{FONT};font-size:24px;line-height:1.25;'
        f'font-weight:700;letter-spacing:-0.01em;color:{INK};">{esc(text)}</h1>'
    )


def button(label: str, url: str, *, top: int = 28) -> str:
    """A bulletproof button: the cell is the colour, so Outlook draws it too. Square, like the app's."""
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin-top:{top}px;">'
        f'<tr><td bgcolor="{FOREST}" style="background-color:{FOREST};">'
        f'<a href="{esc(url)}" target="_blank" style="display:inline-block;padding:14px 28px;'
        f"font-family:{FONT};font-size:16px;line-height:1.2;font-weight:600;color:#ffffff;"
        f'text-decoration:none;border:1px solid {FOREST};">{esc(label)}</a>'
        f"</td></tr></table>"
    )


def fallback_link(url: str) -> str:
    """The link written out, for a client that blocks the button or a person who'd rather paste it."""
    return (
        f'<p class="ink2" style="margin:24px 0 0 0;font-family:{FONT};font-size:13px;line-height:1.5;color:{INK_2};">'
        f"Or paste this link into your browser:<br>"
        f'<a class="link" href="{esc(url)}" target="_blank" style="color:{FOREST};word-break:break-all;">{esc(url)}</a></p>'
    )


def link(label: str, url: str) -> str:
    return f'<a class="link" href="{esc(url)}" target="_blank" style="color:{FOREST};text-decoration:underline;">{esc(label)}</a>'


def _preheader(text: str) -> str:
    # Hidden: the line an inbox shows after the subject. The trailing spacers stop a client filling
    # the rest of the preview with the email's first words.
    spacer = "&#8199;&#65279;&#847; " * 40
    return (
        f'<div style="display:none;max-height:0;max-width:0;overflow:hidden;mso-hide:all;font-size:1px;'
        f'line-height:1px;color:{PAGE};opacity:0;">{esc(text)}{spacer}</div>'
    )


def _brand(logo_url: str) -> str:
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
        f'<td style="padding-right:10px;vertical-align:middle;">'
        f'<img src="{esc(logo_url)}" width="32" height="32" alt="" '
        'style="display:block;width:32px;height:32px;border:0;outline:none;text-decoration:none;"></td>'
        f'<td class="ink" style="vertical-align:middle;font-family:{FONT};font-size:18px;line-height:1;'
        f'font-weight:700;letter-spacing:0.08em;color:{INK};">WERA</td>'
        "</tr></table>"
    )


def page(*, title: str, preheader: str, logo_url: str, body_html: str, footer_html: str) -> str:
    """The whole email: brand row, a white card with a forest rule on top, and the footer under it."""
    return f"""<!DOCTYPE html>
<html lang="en" xmlns="http://www.w3.org/1999/xhtml">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="format-detection" content="telephone=no, date=no, address=no, email=no">
<meta name="color-scheme" content="light dark">
<meta name="supported-color-schemes" content="light dark">
<title>{esc(title)}</title>
<style>{_STYLE}</style>
</head>
<body class="bg-page" style="margin:0;padding:0;background-color:{PAGE};">
{_preheader(preheader)}
<table role="presentation" class="bg-page" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="{PAGE}" style="background-color:{PAGE};">
<tr><td align="center" style="padding:32px 16px;">
<table role="presentation" class="w-card" width="600" cellpadding="0" cellspacing="0" border="0" style="width:600px;max-width:600px;">
<tr><td style="padding:0 0 16px 0;">{_brand(logo_url)}</td></tr>
<tr><td class="bg-card" bgcolor="{SURFACE}" style="background-color:{SURFACE};border:1px solid {LINE};border-top:4px solid {FOREST};">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
<tr><td class="px" style="padding:40px 48px;">
{body_html}
</td></tr>
</table>
</td></tr>
<tr><td style="padding:20px 4px 0 4px;">
<p class="ink2" style="margin:0;font-family:{FONT};font-size:13px;line-height:1.5;color:{INK_2};">{footer_html}</p>
<p class="ink2" style="margin:12px 0 0 0;font-family:{FONT};font-size:12px;line-height:1.5;color:{INK_2};">WERA &middot; {esc(TAGLINE)}</p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>
"""
