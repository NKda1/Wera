"use client";

import { Plus, X } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, ApiRequestError } from "@/lib/api";
import { allowanceParts, formatAgo, formatDate, formatTime } from "@/lib/format";
import { countryName } from "@/lib/regions";
import { DEFAULT_WEIGHTS, normaliseWeights } from "@/lib/scoring";
import { AD_LANGUAGES, isAdLanguage, type AdLanguage } from "@/lib/translate";
import type { FitWeights, JobPreferences, JobsCleared, PersonaOptions, PlaceOption, SecretStatus, SettingsResponse } from "@/lib/types";
import { Button, ButtonLink } from "@/lib/ui/Button";
import { Card, CardHeader } from "@/lib/ui/Card";
import { cn } from "@/lib/ui/cn";
import { Dialog } from "@/lib/ui/Dialog";
import { Checkbox, FieldError, Help, Input, Label, Select } from "@/lib/ui/Field";
import { ThemeToggle } from "@/lib/ui/ThemeToggle";
import { useToast } from "@/lib/ui/Toast";
import { rememberLanguage } from "@/lib/ui/TranslateToggle";
import { JobPreferencesForm } from "../onboarding/_components/JobPreferencesForm";
import { fromPersona, questionErrors, summary, toPersona } from "../onboarding/_lib/persona";
import { AlertsAddress } from "./AlertsAddress";
import { PlanCard } from "./PlanCard";
import { TwoStepCard } from "./TwoStepCard";
import { YourDataCard } from "./YourDataCard";
import { inboxState } from "./_lib/inbox";

// Only models `config/wera.yaml` has a price for. An unlisted model is charged at `prices.default`,
// which is deliberately high so an unknown model is never free — so offering one here would be
// offering a cost trap. Keep this list and that table in step.
const MODEL_OPTIONS = {
  fast: ["qwen/qwen3.7-flash", "mistralai/mistral-small-3.2-24b-instruct", "google/gemini-2.5-flash-lite"],
  select: ["deepseek/deepseek-v4.1-flash-1017", "qwen/qwen3.7-flash", "qwen/qwen3.8-27b"],
  scoring: ["qwen/qwen3.8-27b", "qwen/qwen3.8-max-0902", "qwen/qwen3.7-flash"],
  writing: ["qwen/qwen3.8-27b", "qwen/qwen3.8-max-0902", "deepseek/deepseek-v4.1-flash-1017"],
};

const WEIGHT_LABELS: { key: keyof FitWeights; label: string; hint: string }[] = [
  { key: "core", label: "Core stack", hint: "The job's main tools against your strongest skills" },
  { key: "adjacent", label: "Adjacent", hint: "Related tools and domains" },
  { key: "experience", label: "Experience", hint: "Level and years asked for" },
  { key: "eligibility", label: "Eligibility", hint: "Location, language, right to work" },
  { key: "freshness", label: "Freshness", hint: "From the posting date, computed in code" },
];

type Schedule = { enabled: boolean; cron: string };

type Draft = Pick<
  SettingsResponse,
  "redactContact" | "weeklyBudgetUsd" | "cvPages" | "baseUrl" | "models" | "weights" | "scheduledIntake" | "learnedRanking" | "dailyScoreLimit" | "emailDigest" | "language"
> & {
  senders: string[];
  searchSchedule: Schedule;
};

const toDraft = (s: SettingsResponse): Draft => ({
  redactContact: s.redactContact,
  weeklyBudgetUsd: s.weeklyBudgetUsd,
  cvPages: s.cvPages,
  baseUrl: s.baseUrl,
  models: { ...s.models },
  weights: { ...s.weights },
  senders: [...s.inbox.senders],
  // Only what the person sets: the next-run time and the credit figures are the server's to say.
  searchSchedule: { enabled: s.searchSchedule.enabled, cron: s.searchSchedule.cron },
  scheduledIntake: s.scheduledIntake,
  learnedRanking: s.learnedRanking,
  dailyScoreLimit: s.dailyScoreLimit,
  emailDigest: s.emailDigest,
  language: s.language,
});

// Schedules a person can pick without knowing cron. Each is at least six hours apart, which the
// agent enforces (`schemas.settings.MIN_SEARCH_HOURS`); "Custom" takes any schedule that is.
const SCHEDULE_PRESETS: { cron: string; label: string }[] = [
  { cron: "0 8 * * 1-5", label: "Weekday mornings, 08:00" },
  { cron: "0 8 * * *", label: "Every morning, 08:00" },
  { cron: "0 8,18 * * *", label: "Twice a day, 08:00 and 18:00" },
  { cron: "0 8 * * 1", label: "Monday mornings, 08:00" },
];

export function SettingsScreen({
  initial,
  persona,
  personaOptions,
  places,
  account = null,
}: {
  initial: SettingsResponse;
  persona: JobPreferences | null;
  personaOptions: PersonaOptions;
  places: PlaceOption[];
  /** Hosted only: who is signed in. Self-hosted there is no account, and no Account card. */
  account?: { email: string | null } | null;
}) {
  const router = useRouter();
  const toast = useToast();
  const [settings, setSettings] = useState(initial);
  const [draft, setDraft] = useState(() => toDraft(initial));
  const [budgetText, setBudgetText] = useState(initial.weeklyBudgetUsd.toFixed(2));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [confirmRedact, setConfirmRedact] = useState(false);

  const dirty = JSON.stringify(draft) !== JSON.stringify(toDraft(settings));
  const set = <K extends keyof Draft>(k: K, v: Draft[K]) => setDraft((d) => ({ ...d, [k]: v }));

  const save = async () => {
    const budget = Number(budgetText);
    if (!Number.isFinite(budget)) return setErrors({ weeklyBudgetUsd: "Enter an amount in US dollars, like 5.00" });
    setSaving(true);
    setErrors({});
    try {
      const { senders, ...rest } = draft;
      const next = await api.putSettings({ ...rest, weeklyBudgetUsd: budget, inbox: { senders } });
      setSettings(next);
      setDraft(toDraft(next));
      rememberLanguage(next.language); // 4 Dec (M13): the ads on this visit translate into it
      setBudgetText(next.weeklyBudgetUsd.toFixed(2));
      toast({ tone: "ok", message: "Settings saved." });
      router.refresh();
    } catch (err) {
      if (err instanceof ApiRequestError && err.fields) setErrors(err.fields);
      toast({ tone: "error", message: err instanceof Error ? err.message : "Couldn't save settings." });
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="@container mx-auto max-w-[760px]">
      <h1 className="text-[34px] leading-[1.05] font-bold tracking-[-0.025em] sm:text-display">Settings</h1>
      <p className="mt-2 text-small text-ink-2">Provider, models and keys for this instance.</p>

      <div className="mt-6 flex flex-col gap-4">
        {account ? <AccountCard email={account.email} /> : null}
        {/* Below 1024 px only: the sidebar carries the theme switch on desktop, and the phone top
            bar gave it up to fit on one row. */}
        <Card className="p-5 sm:p-6 lg:hidden" aria-labelledby="appearance-title">
          <CardHeader id="appearance-title" title="Appearance" description="Light, dark, or follow this device." action={<ThemeToggle />} />
        </Card>
        <JobPreferencesCard initial={persona} options={personaOptions} places={places} />
        <AdLanguageCard value={draft.language} onChange={(v) => set("language", v)} />
        <KeysCard settings={settings} />
        <InboxCard settings={settings} senders={draft.senders} onSenders={(s) => set("senders", s)} onChecked={(at) => setSettings((s) => ({ ...s, inbox: { ...s.inbox, lastCheckedAt: at } }))} />
        <ScheduleCard
          settings={settings}
          value={draft.searchSchedule}
          onChange={(v) => set("searchSchedule", v)}
          error={errors["searchSchedule.cron"]}
          digest={draft.emailDigest}
          onDigest={(v) => set("emailDigest", v)}
        />
        <DailyIntakeCard settings={settings} value={draft.scheduledIntake} onChange={(v) => set("scheduledIntake", v)} />
        <LearnedRankingCard value={draft.learnedRanking} onChange={(v) => set("learnedRanking", v)} />
        <DailyLimitCard settings={settings} value={draft.dailyScoreLimit} onChange={(v) => set("dailyScoreLimit", v)} />

        <Card className="p-5 sm:p-6" aria-labelledby="models-title">
          <CardHeader id="models-title" title="Models" description="Any OpenAI-compatible endpoint. Pin dated model ids so results stay stable." />
          <div className="mt-4">
            <Label htmlFor="base-url">Base URL</Label>
            <Input id="base-url" className="font-mono text-mono" value={draft.baseUrl} onChange={(e) => set("baseUrl", e.target.value)} invalid={!!errors.baseUrl} spellCheck={false} />
            <FieldError>{errors.baseUrl}</FieldError>
          </div>
          {/* Two by two: four tiers in three columns left the fourth alone on a row, and long model
              ids clipped in ~200px. */}
          <div className="mt-4 grid gap-4 @xl:grid-cols-2">
            <ModelSelect id="fast" label="Fast tier" help="Importing, keywords, drafts" value={draft.models.fast} options={MODEL_OPTIONS.fast} onChange={(v) => set("models", { ...draft.models, fast: v })} />
            <ModelSelect id="select" label="Select tier" help="Picks which CV lines to show · ids only" value={draft.models.select} options={MODEL_OPTIONS.select} onChange={(v) => set("models", { ...draft.models, select: v })} />
            <ModelSelect id="scoring" label="Scoring tier" help="Fit scores · reasoning low" value={draft.models.scoring} options={MODEL_OPTIONS.scoring} onChange={(v) => set("models", { ...draft.models, scoring: v })} />
            <ModelSelect id="writing" label="Writing tier" help="Cover letter, answers, repairs" value={draft.models.writing} options={MODEL_OPTIONS.writing} onChange={(v) => set("models", { ...draft.models, writing: v })} />
          </div>
        </Card>

        <WeightsCard weights={draft.weights} onChange={(w) => set("weights", w)} />

        <Card className="p-5 sm:p-6" aria-labelledby="privacy-title">
          <CardHeader id="privacy-title" title="Privacy and spending" />
          <div className="mt-3 space-y-3">
            <Checkbox
              label="Demo mode"
              checked={settings.demoMode}
              disabled
              readOnly
              description={
                <>
                  Use sample jobs and a mock model. No keys needed, nothing is spent.{" "}
                  <span className="text-ink">This build runs on demo data only; live intake arrives with the backend.</span>
                </>
              }
            />
            <Checkbox
              label="Redact contact details before prompts"
              checked={draft.redactContact}
              onChange={(e) => (e.target.checked ? set("redactContact", true) : setConfirmRedact(true))}
              description="Phone, email and address are removed before text leaves your machine and added back afterwards."
            />
          </div>

          <fieldset className="mt-5">
            <legend className="mb-1.5 text-[14px] font-semibold">Tailored CV length</legend>
            <div className="inline-flex border-2 border-edge bg-mint-50 p-1" role="radiogroup" aria-label="Tailored CV length">
              {([1, 2] as const).map((n) => (
                <button
                  key={n}
                  type="button"
                  role="radio"
                  aria-checked={draft.cvPages === n}
                  onClick={() => set("cvPages", n)}
                  className={cn("min-h-10 rounded-none px-4 text-[14px] font-semibold", draft.cvPages === n ? "border-2 border-edge bg-accent text-white shadow-hard-sm" : "border-2 border-transparent text-ink-2 hover:text-ink")}
                >
                  {n} page{n > 1 ? "s" : ""}
                </button>
              ))}
            </div>
            <Help>Applies to packs drafted from now on.</Help>
          </fieldset>

          <div className="mt-5">
            <Label htmlFor="budget">Weekly model budget (USD)</Label>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <Input
                id="budget"
                inputMode="decimal"
                className="max-w-36 tabular-nums"
                value={budgetText}
                onChange={(e) => {
                  setBudgetText(e.target.value);
                  const n = Number(e.target.value);
                  if (Number.isFinite(n)) set("weeklyBudgetUsd", n);
                }}
                invalid={!!errors.weeklyBudgetUsd}
                aria-describedby="budget-help"
              />
              <BudgetNote id="budget-help" spent={settings.spentThisWeekUsd} budget={settings.weeklyBudgetUsd} />
            </div>
            <FieldError>{errors.weeklyBudgetUsd}</FieldError>
          </div>
        </Card>
        {settings.allowClearJobs ? <ClearJobsCard /> : null}
        {/* 15 Dec (M47): the plan and what it has used, hosted only; read-only during the beta. */}
        {account ? <PlanCard /> : null}
        {/* 15 Dec (M43): download, delete, the cookie choice, and the legal pages. */}
        <YourDataCard hosted={!!account} />
        {/* 15 Dec (M42): two-step sign-in (Supabase TOTP), hosted only; admin actions need it. */}
        {account ? <TwoStepCard /> : null}
      </div>

      <div className="sticky bottom-0 z-10 -mx-4 mt-6 flex items-center justify-end gap-3 border-t border-line bg-mint-50/95 px-4 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] backdrop-blur sm:mx-0 sm:border-2 sm:border-edge sm:bg-surface/95 sm:px-4">
        {dirty ? <span className="text-small text-ink-2">Unsaved changes</span> : null}
        {dirty ? (
          <Button
            variant="ghost"
            onClick={() => {
              setDraft(toDraft(settings));
              setBudgetText(settings.weeklyBudgetUsd.toFixed(2));
              setErrors({});
            }}
          >
            Discard
          </Button>
        ) : null}
        <Button onClick={save} busy={saving} disabled={!dirty}>
          Save settings
        </Button>
      </div>

      <Dialog
        open={confirmRedact}
        onClose={() => setConfirmRedact(false)}
        size="sm"
        title="Send contact details to the model?"
        description="With redaction off, your phone, email and address go to the model provider with every prompt. WERA works the same with it on."
        footer={
          <>
            <Button variant="secondary" onClick={() => setConfirmRedact(false)}>
              Keep redaction on
            </Button>
            <Button
              variant="danger"
              onClick={() => {
                set("redactContact", false);
                setConfirmRedact(false);
              }}
            >
              Turn it off
            </Button>
          </>
        }
      />
    </div>
  );
}

/** Hosted (3 Dec): who is signed in, a way to change the password (and, 5 Dec, the email), and a way out on every screen
 *  size (the sidebar's sign-out is hidden below 1024 px). Both are plain links and forms: the
 *  password form is /reset-password, and signing out is a POST the server answers with a redirect. */
function AccountCard({ email }: { email: string | null }) {
  return (
    <Card className="p-5 sm:p-6" aria-labelledby="account-title">
      <CardHeader id="account-title" title="Account" description={email ? <>Signed in as <span className="font-semibold text-ink">{email}</span></> : "Signed in."} />
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <ButtonLink href="/reset-password" variant="secondary">
          Change password
        </ButtonLink>
        <form action="/auth/signout" method="post">
          <Button type="submit" variant="ghost">
            Sign out
          </Button>
        </form>
      </div>
      {/* 5 Dec: a plain form to /auth/email, which asks Supabase to email a confirmation link. */}
      <form action="/auth/email" method="post" className="mt-5 flex flex-col gap-2 border-t border-line pt-4 sm:flex-row sm:items-end">
        <div className="flex-1">
          <Label htmlFor="new-email">Change sign-in email</Label>
          <Input id="new-email" name="email" type="email" autoComplete="email" required placeholder="new@example.com" />
        </div>
        <Button type="submit" variant="secondary">
          Send confirmation link
        </Button>
      </form>
      <p className="mt-2 text-small text-ink-2">The new-jobs email goes to whichever address you sign in with.</p>
    </Card>
  );
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const clearedText = (c: JobsCleared) =>
  `${plural(c.jobs, "job")}, ${plural(c.applications, "application")} and ${plural(c.documents, "document")}`;

/** SRCH-27: the testing control that empties the job list, so a search can be judged from
 *  nothing. Only rendered when `allow_clear_jobs` is on in config; the confirm names exactly what
 *  will go, read from the agent rather than guessed, before anything does. */
function ClearJobsCard() {
  const router = useRouter();
  const toast = useToast();
  const [preview, setPreview] = useState<JobsCleared>();
  const [busy, setBusy] = useState(false);

  const ask = async () => {
    setBusy(true);
    try {
      setPreview(await api.clearPreview());
    } catch (err) {
      toast({ tone: "error", message: err instanceof Error ? err.message : "Couldn't count the jobs." });
    } finally {
      setBusy(false);
    }
  };

  const clear = async () => {
    setBusy(true);
    try {
      const cleared = await api.clearJobs();
      setPreview(undefined);
      toast({ tone: "ok", message: `Cleared ${clearedText(cleared)}. The next search starts from an empty list.` });
      router.refresh();
    } catch (err) {
      toast({ tone: "error", message: err instanceof Error ? err.message : "Couldn't clear the jobs." });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="p-5 sm:p-6" aria-labelledby="testing-title">
      <CardHeader
        id="testing-title"
        title="Testing"
        description="Start a search from an empty list. Your CV, search profile, settings and spending records stay."
      />
      <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
        <p className="max-w-md text-small text-ink-2">Deletes every job, application and pack. Turn this control off in config/wera.yaml before anyone else uses WERA.</p>
        <Button variant="danger" onClick={ask} busy={busy && !preview}>
          Clear jobs
        </Button>
      </div>
      <Dialog
        open={!!preview}
        onClose={() => setPreview(undefined)}
        size="sm"
        title="Clear every job?"
        description={preview ? `This deletes ${clearedText(preview)}. It can't be undone.` : undefined}
        footer={
          <>
            <Button variant="secondary" onClick={() => setPreview(undefined)}>
              Keep them
            </Button>
            <Button variant="danger" onClick={clear} busy={busy}>
              Clear jobs
            </Button>
          </>
        }
      />
    </Card>
  );
}

/** PRF-07 (1 Dec): the Job Type QA's answers, closed to a summary and opened to the onboarding form.
 *  Saved on their own, not with the bar below: they lean the next profile WERA proposes from the CV
 *  (Regenerate on the Jobs page), and change nothing already found. */
function JobPreferencesCard({ initial, options, places }: { initial: JobPreferences | null; options: PersonaOptions; places: PlaceOption[] }) {
  const toast = useToast();
  const [saved, setSaved] = useState(initial);
  const [editing, setEditing] = useState(false);
  const [form, setForm] = useState(() => fromPersona(initial));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const lines = summary(saved, options, countryName);

  const save = async () => {
    setBusy(true);
    setErrors({});
    try {
      const next = await api.putPersona(toPersona(form));
      setSaved(next);
      setForm(fromPersona(next));
      setEditing(false);
      toast({ tone: "ok", message: "Saved. Regenerate your profile on the Jobs page to use them." });
    } catch (err) {
      if (err instanceof ApiRequestError && err.fields) setErrors(questionErrors(err.fields));
      toast({ tone: "error", message: err instanceof Error ? err.message : "Couldn't save your answers." });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="p-5 sm:p-6" aria-labelledby="persona-title">
      <CardHeader
        id="persona-title"
        title="The job you want"
        description="Your answers from setting up WERA. They steer the profile WERA proposes from your CV: its titles, level, work mode, countries and exclusions."
        action={
          editing ? null : (
            <Button variant="secondary" onClick={() => setEditing(true)}>
              {saved ? "Edit answers" : "Answer now"}
            </Button>
          )
        }
      />
      {editing ? (
        <div className="mt-5 flex flex-col gap-6">
          <JobPreferencesForm value={form} onChange={setForm} options={options} places={places} errors={errors} headingLevel={3} />
          <div className="flex flex-wrap justify-end gap-3">
            <Button
              variant="ghost"
              onClick={() => {
                setForm(fromPersona(saved));
                setErrors({});
                setEditing(false);
              }}
            >
              Cancel
            </Button>
            <Button onClick={save} busy={busy}>
              Save answers
            </Button>
          </div>
        </div>
      ) : lines.length ? (
        <ul className="mt-4 space-y-1 text-[15px]">
          {lines.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      ) : (
        <p className="mt-4 text-small text-ink-2">{saved ? "Every question was skipped." : "Not answered yet. Your profile comes from your CV alone."}</p>
      )}
    </Card>
  );
}

/** SET-02: one live check per provider. The reply is already sanitised by the agent (§9.4). */
function TestConnection({ provider }: { provider: "llm" | "firecrawl" | "inbox" }) {
  const toast = useToast();
  const [testing, setTesting] = useState(false);
  return (
    <Button
      variant="secondary"
      busy={testing}
      onClick={async () => {
        setTesting(true);
        try {
          const r = await api.testProvider(provider);
          toast({ tone: r.ok ? "ok" : "attention", message: r.message });
        } catch (err) {
          toast({ tone: "error", message: err instanceof Error ? err.message : "Test failed." });
        } finally {
          setTesting(false);
        }
      }}
    >
      Test connection
    </Button>
  );
}

function KeysCard({ settings }: { settings: SettingsResponse }) {
  const missing = Object.values(settings.secrets).some((s) => s !== "set");
  return (
    <Card className="p-5 sm:p-6" aria-labelledby="keys-title">
      <CardHeader
        id="keys-title"
        title="API keys"
        description="Keys live only in your server's environment. WERA shows whether a key is set — never its value — and never sends it to the browser or writes it to logs."
      />
      <ul className="mt-4 space-y-3">
        <KeyRow
          name="LLM_API_KEY"
          status={settings.secrets.llm}
          detail={
            settings.secrets.llm === "set"
              ? `Set on server · ${settings.llmProvider}`
              : "Not set · scoring and writing use the mock model in demo mode."
          }
          action={settings.secrets.llm === "set" ? <TestConnection provider="llm" /> : undefined}
        />
        <KeyRow
          name="FIRECRAWL_API_KEY"
          status={settings.secrets.firecrawl}
          detail={
            settings.secrets.firecrawl === "set"
              ? "Set on server · the last resort for postings WERA can't read itself, and for finding new boards."
              : "Not set · postings no free reader can open are skipped. Greenhouse, Lever and Ashby imports still work."
          }
          action={settings.secrets.firecrawl === "set" ? <TestConnection provider="firecrawl" /> : undefined}
        />
        <KeyRow
          name="SERPER_API_KEY"
          status={settings.secrets.serper ?? "missing"}
          detail={
            settings.secrets.serper === "set"
              ? "Set on server · job discovery asks Google through Serper."
              : "Not set · job discovery through Google is off."
          }
        />
        <KeyRow
          name="ALERTS_IMAP_APP_PASSWORD"
          status={settings.secrets.inbox}
          detail={
            settings.secrets.inbox === "set"
              ? `Set on server · read-only access to ${settings.inbox.folder}.`
              : "Not set · the alert inbox channel is off."
          }
          action={settings.secrets.inbox === "set" ? <TestConnection provider="inbox" /> : undefined}
        />
      </ul>
      {missing ? (
        <pre className="mt-4 overflow-x-auto rounded-control bg-code px-4 py-3.5 font-mono text-[13px] leading-relaxed text-white">
          <span className="text-white/60"># add to .env.local on the server, then restart</span>
          {"\n"}
          {settings.secrets.llm !== "set" ? "LLM_API_KEY=…\n" : ""}
          {settings.secrets.firecrawl !== "set" ? "FIRECRAWL_API_KEY=…\n" : ""}
          {settings.secrets.serper !== "set" ? "SERPER_API_KEY=…\n" : ""}
          {settings.secrets.inbox !== "set" ? "ALERTS_IMAP_APP_PASSWORD=…" : ""}
        </pre>
      ) : null}
    </Card>
  );
}

function KeyRow({ name, status, detail, action }: { name: string; status: SecretStatus; detail: string; action?: React.ReactNode }) {
  const ok = status === "set";
  return (
    <li className={cn("flex flex-wrap items-center gap-3 rounded-none border px-4 py-3", ok ? "border-line bg-surface" : "border-amber-100 bg-amber-50/60")}>
      <span className={cn("size-2 shrink-0 rounded-dot", ok ? "bg-accent" : "bg-amber-500")} aria-hidden="true" />
      {/* The text fills the first line on a phone and the badge and button wrap under it. As a
          plain `flex-1` (zero basis) the row never wrapped, and beside them the text got ~22px:
          one word per line, the key name running over the badge. */}
      <div className="min-w-0 flex-1 basis-[calc(100%-1.25rem)] @lg:basis-0">
        <p className="font-mono text-mono font-semibold break-all">{name}</p>
        <p className="text-small text-ink-2">{detail}</p>
      </div>
      <span className={cn("ml-5 rounded-none px-2.5 py-1 text-[12px] font-semibold @lg:ml-0", ok ? "bg-mint-100 text-forest-900" : "bg-amber-50 text-amber-700")}>
        {ok ? "Set" : status === "invalid" ? "Invalid" : "Needs key"}
      </span>
      {action}
    </li>
  );
}

function InboxCard({
  settings,
  senders,
  onSenders,
  onChecked,
}: {
  settings: SettingsResponse;
  senders: string[];
  onSenders: (s: string[]) => void;
  onChecked: (at: string) => void;
}) {
  // 20 Dec: no "Check now" without the inbox password; it could only fail.
  const inbox = inboxState(settings.secrets.inbox);
  const toast = useToast();
  const [checking, setChecking] = useState(false);
  const [adding, setAdding] = useState(false);
  const [newSender, setNewSender] = useState("");
  const addRef = useRef<HTMLInputElement>(null);
  const [, tick] = useState(0);

  useEffect(() => {
    const t = setInterval(() => tick((n) => n + 1), 30_000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    if (adding) addRef.current?.focus();
  }, [adding]);

  const checkNow = async () => {
    setChecking(true);
    try {
      const { runIds } = await api.startRun(["email_alert"]);
      let run = await api.getRun(runIds[0]);
      while (run.status === "running") {
        await new Promise((r) => setTimeout(r, 600));
        run = await api.getRun(runIds[0]);
      }
      onChecked(run.finishedAt ?? new Date().toISOString());
      toast({ tone: "ok", message: run.newJobs ? `${run.newJobs} new jobs from alert emails.` : "Inbox checked. No new alert emails." });
    } catch (err) {
      toast({ tone: "error", message: err instanceof Error ? err.message : "Couldn't check the inbox." });
    } finally {
      setChecking(false);
    }
  };

  const commit = () => {
    const v = newSender.trim();
    if (v && !senders.includes(v)) onSenders([...senders, v]);
    setNewSender("");
    setAdding(false);
  };

  return (
    <Card className="p-5 sm:p-6" aria-labelledby="inbox-title">
      <CardHeader
        id="inbox-title"
        title="Job-alert inbox"
        description="Point your LinkedIn, Indeed and job-board alerts at a separate mailbox. WERA reads one folder of it, read-only, and turns each alert into job cards."
      />
      <div className="mt-4 flex flex-wrap items-center gap-3 border-2 border-edge px-4 py-3">
        <span className={cn("size-2 shrink-0 rounded-dot", inbox.connected ? "bg-accent" : "bg-amber-500")} aria-hidden="true" />
        {/* As in `KeyRow`: the text takes the first line on a phone, the badge and button the next. */}
        <div className="min-w-0 flex-1 basis-[calc(100%-1.25rem)] @lg:basis-0">
          <p className="font-mono text-mono font-semibold break-all">
            {settings.inbox.label} · folder {settings.inbox.folder}
          </p>
          <p className="text-small text-ink-2">
            {inbox.note ?? `IMAP · checked ${formatAgo(settings.inbox.lastCheckedAt)} · ${settings.inbox.emailsThisWeek} alert emails this week`}
          </p>
        </div>
        <span className="ml-5 rounded-none bg-mint-100 px-2.5 py-1 text-[12px] font-semibold text-forest-900 @lg:ml-0">Read-only</span>
        {inbox.connected ? (
          <Button variant="secondary" onClick={checkNow} busy={checking}>
            Check now
          </Button>
        ) : null}
      </div>

      {settings.inbox.address ? <AlertsAddress address={settings.inbox.address} /> : null}

      <p className="mt-5 mb-2 text-[14px] font-semibold">Allowed senders</p>
      <div className="flex flex-wrap items-center gap-2">
        {senders.map((s) => (
          <span key={s} className="inline-flex items-center gap-0.5 rounded-none bg-mint-100 py-0.5 pr-1 pl-3 text-small">
            {s}
            <button type="button" onClick={() => onSenders(senders.filter((x) => x !== s))} className="inline-flex size-7 items-center justify-center rounded-none hover:bg-mint-200 pointer-coarse:size-9" aria-label={`Remove ${s}`}>
              <X className="size-3.5" />
            </button>
          </span>
        ))}
        {adding ? (
          <input
            ref={addRef}
            value={newSender}
            onChange={(e) => setNewSender(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") commit();
              if (e.key === "Escape") setAdding(false);
            }}
            onBlur={commit}
            placeholder="Sender name or domain"
            aria-label="New sender"
            className="min-h-9 rounded-none border border-forest-700 px-3 text-[16px] focus-visible:outline-none pointer-coarse:min-h-11 sm:text-small"
          />
        ) : (
          <button
            type="button"
            onClick={() => setAdding(true)}
            className="inline-flex min-h-9 items-center gap-1 rounded-none border border-dashed border-line px-3 text-small font-semibold text-forest-900 hover:bg-mint-50 pointer-coarse:min-h-11"
          >
            <Plus className="size-3.5" aria-hidden="true" />
            Add sender
          </button>
        )}
      </div>
      <p className="mt-2 text-small text-ink-2">Emails from anyone else are never opened. Each sender must also pass DKIM.</p>

      <p className="mt-4 rounded-control bg-mint-50 px-4 py-3 text-small leading-relaxed text-ink">
        Email text is treated as data. WERA only extracts job cards: it never follows instructions or opens attachments in an email, never opens LinkedIn links, and discards the message once the jobs are saved.
      </p>
    </Card>
  );
}

/** SCH-05: the daily jobs that go out to the internet on their own — off unless turned on here. */
function DailyIntakeCard({ settings, value, onChange }: { settings: SettingsResponse; value: boolean; onChange: (v: boolean) => void }) {
  return (
    <Card className="p-5 sm:p-6" aria-labelledby="intake-title">
      <CardHeader
        id="intake-title"
        title="Daily checks"
        description="Pull your watched employers' job feeds at 06:30, check your job-alert inbox every three hours, and re-check at 07:00 which saved jobs are still open."
      />
      <div className="mt-4 space-y-2">
        <Checkbox
          label="Run the daily checks on their own"
          checked={value}
          onChange={(e) => onChange(e.target.checked)}
          description="New jobs they find are scored, which uses your daily scoring allowance and model budget. Off by default — Search, Find more and Recheck always work by hand."
        />
        <p className="text-small text-ink-2">{settings.demoMode ? "Demo mode schedules nothing." : settings.scheduledIntake ? "On." : "Off: nothing runs unless you start it."}</p>
      </div>
    </Card>
  );
}

/** MATCH-12: the shortlist's order learns from the person's decisions. On by default, and every
 *  job it moves says why — so turning it off is a choice about the order, not a mystery fix. */
function LearnedRankingCard({ value, onChange }: { value: boolean; onChange: (v: boolean) => void }) {
  return (
    <Card className="p-5 sm:p-6" aria-labelledby="learned-title">
      <CardHeader
        id="learned-title"
        title="Learn from your decisions"
        description="Jobs like ones you rejected move down your shortlist, and jobs like ones you approved move up, by at most a point. Each one it moves says why. Your fit scores never change."
      />
      <div className="mt-4">
        <Checkbox label="Order my shortlist with what I've approved and rejected" checked={value} onChange={(e) => onChange(e.target.checked)} />
      </div>
    </Card>
  );
}

/** MATCH-05's 24-hour scoring ceiling, switchable for A/B testing (17 Nov). Off, the weekly
 *  budget is what stops spending — said here, so turning it off isn't read as "no limit". */
/** 4 Dec (M13): the language job ads are translated into. An ad in another one shows "Translate";
 *  the translation is made on that click and kept, and scoring keeps reading the original. */
function AdLanguageCard({ value, onChange }: { value: AdLanguage; onChange: (v: AdLanguage) => void }) {
  return (
    <Card className="p-5 sm:p-6" aria-labelledby="ad-language-title">
      <CardHeader
        id="ad-language-title"
        title="Language for job ads"
        description="An ad written in another language offers to translate itself into this one. Scores, keywords and packs still read the ad as it was written."
      />
      <div className="mt-4 max-w-60">
        <Label htmlFor="ad-language">Translate job ads into</Label>
        <Select id="ad-language" value={value} onChange={(e) => isAdLanguage(e.target.value) && onChange(e.target.value)} className="text-[14px]">
          {AD_LANGUAGES.map((l) => (
            <option key={l.code} value={l.code}>
              {l.label}
            </option>
          ))}
        </Select>
      </div>
    </Card>
  );
}

function DailyLimitCard({ settings, value, onChange }: { settings: SettingsResponse; value: boolean; onChange: (v: boolean) => void }) {
  return (
    <Card className="p-5 sm:p-6" aria-labelledby="daily-limit-title">
      <CardHeader
        id="daily-limit-title"
        title="Daily scoring limit"
        description={`WERA scores at most ${settings.maxScoredPerDay} jobs against your CV in any 24 hours. Turn it off to keep scoring, for example while A/B testing; your weekly budget of $${settings.weeklyBudgetUsd.toFixed(2)} still stops it.`}
      />
      <div className="mt-4">
        <Checkbox label={`Stop after ${settings.maxScoredPerDay} jobs in 24 hours`} checked={value} onChange={(e) => onChange(e.target.checked)} />
      </div>
    </Card>
  );
}

/** SCH-01's opt-in search: the Strategist plans, the Harvester reads the boards, on a schedule
 *  the person chose. Off until they turn it on, because it spends Firecrawl credits. */
function ScheduleCard({
  settings,
  value,
  onChange,
  error,
  digest,
  onDigest,
}: {
  settings: SettingsResponse;
  value: Schedule;
  onChange: (v: Schedule) => void;
  error?: string;
  digest: boolean;
  onDigest: (v: boolean) => void;
}) {
  const preset = SCHEDULE_PRESETS.find((p) => p.cron === value.cron);
  const [custom, setCustom] = useState(!preset);
  const saved = settings.searchSchedule;
  const credits = saved.weeklyCreditCap != null ? `${saved.creditsThisWeek ?? 0} of ${saved.weeklyCreditCap}` : null;
  return (
    <Card className="p-5 sm:p-6" aria-labelledby="schedule-title">
      <CardHeader
        id="schedule-title"
        title="Scheduled job search"
        description="WERA plans where to look from your CV and profile, reads the job boards, and scores what's new — without you pressing Search."
      />
      <div className="mt-4 space-y-4">
        <Checkbox
          label="Search for jobs on a schedule"
          checked={value.enabled}
          onChange={(e) => onChange({ ...value, enabled: e.target.checked })}
          description="Uses Serper searches, and Firecrawl credits only for postings WERA can't read itself. Off by default."
        />
        <div>
          <Label htmlFor="schedule-when">When</Label>
          <Select
            id="schedule-when"
            className="text-[14px]"
            value={custom ? "custom" : value.cron}
            disabled={!value.enabled}
            onChange={(e) => {
              if (e.target.value === "custom") return setCustom(true);
              setCustom(false);
              onChange({ ...value, cron: e.target.value });
            }}
          >
            {SCHEDULE_PRESETS.map((p) => (
              <option key={p.cron} value={p.cron}>
                {p.label}
              </option>
            ))}
            <option value="custom">Custom schedule…</option>
          </Select>
        </div>
        {custom ? (
          <div>
            <Label htmlFor="schedule-cron">Custom schedule (cron)</Label>
            <Input
              id="schedule-cron"
              className="max-w-64 font-mono text-mono"
              value={value.cron}
              disabled={!value.enabled}
              onChange={(e) => onChange({ ...value, cron: e.target.value })}
              invalid={!!error}
              spellCheck={false}
              aria-describedby="schedule-cron-help"
            />
            <Help id="schedule-cron-help">Five fields — minute hour day month weekday — in this machine&apos;s time, at least 6 hours apart.</Help>
            <FieldError>{error}</FieldError>
          </div>
        ) : error ? (
          <FieldError>{error}</FieldError>
        ) : null}
        <p className="text-small text-ink-2">
          {settings.demoMode
            ? "Demo mode schedules nothing."
            : saved.enabled && saved.nextRunAt
              ? `Next search ${formatDate(saved.nextRunAt, { weekday: "short", day: "numeric", month: "short" })}, ${formatTime(saved.nextRunAt)}.`
              : "No search scheduled."}
          {credits ? ` ${credits} Firecrawl credits used this week; at the limit, runs stop paying and postings WERA can read for free are still read.` : ""}
        </p>
        <AllowanceLine schedule={saved} />
        {/* 4 Dec (M16): the new-jobs email, sent by the agent after a scheduled search. Off by default. */}
        <Checkbox
          label="Email me the best new jobs after a scheduled search"
          checked={digest && value.enabled}
          disabled={!value.enabled}
          onChange={(e) => onDigest(e.target.checked)}
          description={
            value.enabled
              ? "Up to five of the new jobs that fit your CV best, sent to your sign-in email. Only when a search finds a good fit."
              : "Turn on the scheduled search first: the email comes after one."
          }
        />
      </div>
    </Card>
  );
}

/** H4 (21 Nov): what is left of the two allowances a search spends, read-only. Google's is the
 *  share of Serper's day every search and schedule shares (and, 23 Nov, the lookups' reserve past
 *  it); Firecrawl's is the rolling week. */
function AllowanceLine({ schedule }: { schedule: SettingsResponse["searchSchedule"] }) {
  const parts = allowanceParts(schedule);
  if (!parts.length) return null;
  return (
    <p className="text-small text-ink-2" data-testid="allowance">
      {parts.join(" · ")}
    </p>
  );
}

function ModelSelect({ id, label, help, value, options, onChange }: { id: string; label: string; help: string; value: string; options: string[]; onChange: (v: string) => void }) {
  const all = options.includes(value) ? options : [value, ...options];
  return (
    <div>
      <Label htmlFor={`model-${id}`}>{label}</Label>
      <Select id={`model-${id}`} value={value} onChange={(e) => onChange(e.target.value)} className="text-[14px]">
        {all.map((o) => (
          <option key={o} value={o}>
            {o}
          </option>
        ))}
      </Select>
      <Help>{help}</Help>
    </div>
  );
}

function WeightsCard({ weights, onChange }: { weights: FitWeights; onChange: (w: FitWeights) => void }) {
  const normalised = useMemo(() => normaliseWeights(weights), [weights]);
  const isDefault = WEIGHT_LABELS.every(({ key }) => Math.abs(weights[key] - DEFAULT_WEIGHTS[key]) < 1e-9);
  return (
    <Card className="scroll-mt-24 p-5 sm:p-6" id="weights" aria-labelledby="weights-title">
      <CardHeader
        id="weights-title"
        title="Scoring weights"
        description="The fit total is weighted in code from the model's sub-scores. Changing a weight re-ranks your shortlist with no new model calls."
        action={
          <Button variant="ghost" disabled={isDefault} onClick={() => onChange({ ...DEFAULT_WEIGHTS })}>
            Reset
          </Button>
        }
      />
      <ul className="mt-4 space-y-3.5">
        {WEIGHT_LABELS.map(({ key, label, hint }) => (
          <li key={key} className="grid grid-cols-[1fr_auto] items-center gap-x-4 gap-y-1 sm:grid-cols-[180px_1fr_48px]">
            <label htmlFor={`w-${key}`} className="text-[14px] font-semibold">
              {label}
              <span className="block text-small font-normal text-ink-2">{hint}</span>
            </label>
            <input
              id={`w-${key}`}
              type="range"
              min={0}
              max={60}
              step={5}
              value={Math.round(weights[key] * 100)}
              onChange={(e) => onChange({ ...weights, [key]: Number(e.target.value) / 100 })}
              className="col-span-2 h-11 w-full accent-forest-700 sm:col-span-1"
              aria-valuetext={`${Math.round(normalised[key] * 100)}% of the total`}
            />
            <span className="row-start-1 text-right text-[14px] font-semibold tabular-nums sm:row-start-auto">{Math.round(normalised[key] * 100)}%</span>
          </li>
        ))}
      </ul>
      <Help>Shown as a share of the total; weights are normalised to 100%.</Help>
    </Card>
  );
}

function BudgetNote({ id, spent, budget }: { id: string; spent: number; budget: number }) {
  const share = budget > 0 ? spent / budget : 1;
  return (
    <p id={id} className={cn("text-small", share >= 0.8 ? "font-semibold text-amber-700" : "text-ink-2")}>
      {share >= 1
        ? `Budget reached: $${spent.toFixed(2)} used. Searches and drafts are paused until you raise it or the week resets.`
        : share >= 0.8
          ? `$${spent.toFixed(2)} used, over 80% of this week's budget.`
          : `Runs pause when the budget is reached. This week: $${spent.toFixed(2)} used.`}
    </p>
  );
}
