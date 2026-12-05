"""4 Dec (M16): Supabase's auth emails, in WERA's look — rendered from `layout`, written to `supabase/templates/`.

Supabase sends these (through Resend, as its custom SMTP) and fills in the Go template tags:
`{{ .SiteURL }}` (the project's Site URL, which must be the public app URL), `{{ .TokenHash }}`,
`{{ .Email }}` and, for an email change, `{{ .NewEmail }}`. Each link goes to the web app's
`/auth/confirm`, which checks the token hash on the server with `verifyOtp`, so a link works on any
device (`apps/web/app/auth/confirm/route.ts`), and then on to `next`.

The HTML files are committed, so the dashboard can be pasted from them without running anything;
`tests/test_email.py` holds them equal to what this renders. After changing the layout or a line:

    uv run --project services/agent python -m wera_agent.email.auth_templates
"""

from dataclasses import dataclass
from urllib.parse import quote

from ..paths import ROOT
from . import layout

TEMPLATES_DIR = ROOT / "supabase" / "templates"
LOGO = "{{ .SiteURL }}/email/logo.png"
FOOTER = "You're getting this because someone used this address on WERA. If it wasn't you, ignore this email."


@dataclass(frozen=True)
class AuthEmail:
    file: str
    config_key: str  # `[auth.email.template.<key>]` in supabase/config.toml
    subject: str
    preheader: str
    heading: str
    lines: tuple[str, ...]
    button: str
    # The `type` /auth/confirm passes to verifyOtp. `email` for a sign-up and a magic link: supabase-js
    # deprecated `signup` and `magiclink` in its favour (the route still takes both, for old links).
    otp_type: str
    next_path: str

    @property
    def url(self) -> str:
        # `next` is encoded, so a landing with its own query (`?invited=1`) stays one parameter.
        nxt = quote(self.next_path, safe="/")
        return f"{{{{ .SiteURL }}}}/auth/confirm?token_hash={{{{ .TokenHash }}}}&type={self.otp_type}&next={nxt}"


EMAILS: tuple[AuthEmail, ...] = (
    AuthEmail(
        file="confirm-signup.html",
        config_key="confirmation",
        subject="Confirm your email for WERA",
        preheader="One click and your WERA account is ready to set up.",
        heading="Confirm your email",
        lines=("Thanks for signing up to WERA. Confirm this is your email address and we'll take you to set up your account.",),
        button="Confirm my email",
        otp_type="email",
        next_path="/onboarding",
    ),
    AuthEmail(
        file="reset-password.html",
        config_key="recovery",
        subject="Reset your WERA password",
        preheader="Choose a new password for your WERA account.",
        heading="Reset your password",
        lines=(
            "Someone asked to reset the password for {{ .Email }} on WERA. Use the button to choose a new one.",
            "If you didn't ask, you can ignore this email and your password stays the same.",
        ),
        button="Choose a new password",
        otp_type="recovery",
        next_path="/reset-password",
    ),
    AuthEmail(
        file="magic-link.html",
        config_key="magic_link",
        subject="Your WERA sign-in link",
        preheader="Sign in to WERA with one click. The link works once.",
        heading="Sign in to WERA",
        lines=("Use the button to sign in as {{ .Email }}. The link works once and expires soon.",),
        button="Sign in",
        otp_type="email",
        next_path="/jobs",
    ),
    AuthEmail(
        file="email-change.html",
        config_key="email_change",
        subject="Confirm your new email for WERA",
        preheader="Confirm the change to your WERA sign-in email.",
        heading="Confirm your new email",
        lines=(
            "You asked to change your WERA sign-in email from {{ .Email }} to {{ .NewEmail }}. Confirm the change to finish.",
        ),
        button="Confirm the change",
        otp_type="email_change",
        # With Supabase's secure email change both addresses get this email, and the change is made
        # once both links are used; the notice says so (`apps/web/lib/ui/NoticeToast.tsx`).
        next_path="/settings?notice=email-changed",
    ),
    AuthEmail(
        file="invite.html",
        config_key="invite",
        subject="You're invited to WERA",
        preheader="Accept your invitation and set up your WERA account.",
        heading="You're invited to WERA",
        lines=(
            "You've been invited to WERA. Your master CV finds the roles, you approve the shortlist, and WERA drafts the application pack.",
            "Accept the invitation to set up your account.",
        ),
        button="Accept the invitation",
        otp_type="invite",
        # An invited account has no password yet: set one first, then on to onboarding (5 Dec).
        next_path="/reset-password?invited=1",
    ),
)


def render(email: AuthEmail) -> str:
    body = "\n".join(
        [
            layout.heading(email.heading),
            *(layout.paragraph(line, top=16) for line in email.lines),
            layout.button(email.button, email.url),
            layout.fallback_link(email.url),
        ]
    )
    return layout.page(
        title=email.subject,
        preheader=email.preheader,
        logo_url=LOGO,
        body_html=body,
        footer_html=layout.esc(FOOTER),
    )


def write() -> list[str]:
    TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
    for email in EMAILS:
        (TEMPLATES_DIR / email.file).write_text(render(email), encoding="utf-8")
    return [email.file for email in EMAILS]


if __name__ == "__main__":
    for name in write():
        print(f"wrote supabase/templates/{name}")
