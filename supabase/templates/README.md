# WERA's auth emails (4 Dec, M16)

Supabase sends the sign-up, password reset, magic link, email change and invite emails. These are
their templates in WERA's look; Resend delivers them as Supabase's custom SMTP.

| File | Dashboard template | Subject | Sent when (5 Dec) | The button lands on |
| --- | --- | --- | --- | --- |
| `confirm-signup.html` | Confirm signup | Confirm your email for WERA | *Create an account* on the sign-in page, or *Send the link again* | `/onboarding` |
| `reset-password.html` | Reset Password | Reset your WERA password | *Forgot your password?* | `/reset-password` |
| `magic-link.html` | Magic Link | Your WERA sign-in link | *Email me a sign-in link* (`/auth/magic`; never creates an account) | `/jobs` |
| `email-change.html` | Change Email Address | Confirm your new email for WERA | Settings → Account → *Change sign-in email* (`/auth/email`) | `/settings`, with a notice |
| `invite.html` | Invite user | You're invited to WERA | Supabase → *Authentication* → *Users* → *Invite user* | `/reset-password?invited=1` (set a password), then `/onboarding` |

With *Secure email change* on (Supabase's default), the change email goes to both the old and the new
address, and the change is made once both links are used. The agent picks up the new address from
the session, so the new-jobs email follows it.

Every link goes to `{{ .SiteURL }}/auth/confirm?token_hash={{ .TokenHash }}&type=…&next=…`, which the
web app checks on the server (`apps/web/app/auth/confirm/route.ts`), so a link works on any device.
The logo is `{{ .SiteURL }}/email/logo.png` (`apps/web/public/email/`), open without a sign-in.

The files are generated. Change the words or the look in
`services/agent/wera_agent/email/auth_templates.py` (and `layout.py`), then:

```sh
uv run --project services/agent python -m wera_agent.email.auth_templates
```

`services/agent/tests/test_email.py` fails if the files and the generator disagree.

## Set it up in the Supabase dashboard

1. **Resend first.** In Resend, the mail subdomain (e.g. `mail.yourdomain.com`) must show as
   *Verified* (its SPF, DKIM and MX records added at your DNS host). Create an API key with
   *Sending access* for that domain.
2. **SMTP.** Supabase → the project → *Authentication* → *Emails* → *SMTP Settings* → turn on
   *Enable custom SMTP*:
   - Sender email: an address on the verified subdomain, e.g. `no-reply@mail.yourdomain.com`
   - Sender name: `WERA`
   - Host: `smtp.resend.com`
   - Port: `465`
   - Username: `resend`
   - Password: the Resend API key
   - Save. Supabase's own mailer limit (a few emails an hour) no longer applies; adjust
     *Authentication* → *Rate Limits* → emails per hour if you need more.
3. **Templates.** *Authentication* → *Emails* → *Templates*. For each row of the table above: open
   the template, set the subject, paste the whole HTML file into the body (source view), save.
4. **Site URL.** *Authentication* → *URL Configuration*: *Site URL* is the public app address — the
   same as `WERA_PUBLIC_URL` (e.g. `https://wera-beta.ngrok.app`), not localhost. Add
   `<that address>/auth/confirm` and `<that address>/auth/callback` to *Redirect URLs*. The logo
   and every link in the emails use the Site URL, so a localhost one gives broken images and links.
5. **Test.** Use *Send test email* in the SMTP settings if shown, then ask for a password reset from
   WERA's sign-in page with your own address: the email should arrive from your sender, in WERA's
   look, and its button should land on the new-password form.

## The agent's own email (the new-jobs digest)

Not sent by Supabase: the agent sends it through Resend's API after a scheduled search, when the
person turns on *Email me the best new jobs after a scheduled search* in Settings. It needs, in the
agent's environment (`.env.local`, or the container's runtime env):

- `RESEND_API_KEY` — the same Resend key
- `EMAIL_FROM` — the sender, e.g. `WERA <jobs@mail.yourdomain.com>`
- `WERA_PUBLIC_URL` — already set for sign-in links; the digest's links and logo use it
- `AGENT_TOKEN` — already set by `pnpm dev`; it signs the digest's off switch (5 Dec)

Each digest carries a signed off switch: the footer's *Turn these emails off* opens `/email/off`
(a confirm page, so a mail scanner opening the link changes nothing), and the `List-Unsubscribe` /
`List-Unsubscribe-Post` headers give Gmail's and Yahoo's own *Unsubscribe* button a one-click POST to
`/email/unsubscribe` (RFC 8058). Both turn `emailDigest` off for the account the link was signed for.
