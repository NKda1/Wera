"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { api, ApiRequestError } from "@/lib/api";
import { countryName } from "@/lib/regions";
import type { JobPreferences, MasterCV, PersonaOptions, SearchProfile, SiteOption } from "@/lib/types";
import { Button } from "@/lib/ui/Button";

import { JobPreferencesForm } from "./_components/JobPreferencesForm";
import { fromPersona, questionErrors, toPersona, unanswered } from "./_lib/persona";

type Step = "qa" | "cv" | "profile";

const STEP_LABELS: Record<Step, string> = { qa: "The job you want", cv: "Your CV", profile: "Your profile" };

// First run for a new account (30 Nov): import the CV, then build the profile from it. Since 1 Dec
// (PRF-07) it starts with the Job Type QA, which asks what kind of job the person wants and replaces
// the old "where" step: its countries question is the same picker. Every question can be skipped,
// and "Skip for now" saves nothing. The CV is read and checked before anything is saved; nothing is
// saved until the person says so at each step.
export function OnboardingFlow({ sites, options, persona }: { sites: SiteOption[]; options: PersonaOptions; persona: JobPreferences | null }) {
  const router = useRouter();
  const [step, setStep] = useState<Step>("qa");
  const [answers, setAnswers] = useState(() => fromPersona(persona));
  const [answerErrors, setAnswerErrors] = useState<Record<string, string>>({});
  const [text, setText] = useState("");
  const [file, setFile] = useState<File>();
  const [read, setRead] = useState<MasterCV>();
  const [proposal, setProposal] = useState<SearchProfile>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);

  const run = async (go: () => Promise<void>) => {
    setBusy(true);
    setError(undefined);
    try {
      await go();
    } catch (err) {
      if (err instanceof ApiRequestError && err.fields) setAnswerErrors(questionErrors(err.fields));
      setError(err instanceof Error ? err.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  };

  const saveAnswers = () => {
    run(async () => {
      setAnswerErrors({});
      const body = toPersona(answers);
      // Nothing answered is the same as skipping: no row, so the profile is built from the CV alone.
      // Answers saved on an earlier visit and now cleared are saved cleared.
      if (!unanswered(body) || persona) await api.putPersona(body);
      setStep("cv");
    });
  };

  const readCv = () =>
    run(async () => {
      const cv = file ? await api.uploadCv(file) : await api.parseCv(text);
      setRead(cv);
    });

  const saveCv = () =>
    run(async () => {
      if (!read) return;
      await api.putCv(read, { replace: true, fresh: false });
      setStep("profile");
    });

  // The agent applies the answers to the proposal (`Store.generate_profile`): their countries, work
  // mode and level replace what it would have proposed, and their deal-breakers join the exclusions.
  const buildProfile = () =>
    run(async () => {
      const result = await api.generateProfile();
      setProposal(result.proposed);
    });

  const saveProfile = () =>
    run(async () => {
      if (!proposal) return;
      await api.putProfile(proposal);
      router.replace("/jobs");
      router.refresh();
    });

  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-8 py-10">
      <ol className="flex flex-wrap gap-4 text-small font-semibold text-ink-2" aria-label="Setup steps">
        {(["qa", "cv", "profile"] as Step[]).map((s, i) => (
          <li key={s} aria-current={s === step ? "step" : undefined} className={s === step ? "text-forest-900" : undefined}>
            {i + 1}. {STEP_LABELS[s]}
          </li>
        ))}
      </ol>

      {error ? (
        <p role="alert" className="text-small text-red-700">
          {error}
        </p>
      ) : null}

      {step === "qa" ? (
        <section className="flex flex-col gap-6" aria-labelledby="qa-title">
          <div className="flex flex-col gap-2">
            <h1 id="qa-title" className="text-[28px] font-bold tracking-[-0.02em]">
              What kind of job are you after?
            </h1>
            <p className="text-[15px] text-ink-2">
              Answer what you like and skip the rest. WERA uses your answers to set up your search; you can change them later in Settings.
            </p>
          </div>
          <JobPreferencesForm value={answers} onChange={setAnswers} options={options} sites={sites} errors={answerErrors} />
          <div className="flex flex-wrap gap-3">
            <Button onClick={saveAnswers} busy={busy}>
              Continue
            </Button>
            <Button variant="ghost" onClick={() => setStep("cv")} disabled={busy}>
              Skip for now
            </Button>
          </div>
        </section>
      ) : null}

      {step === "cv" ? (
        <section className="flex flex-col gap-4">
          <h1 className="text-[28px] font-bold tracking-[-0.02em]">Add your CV</h1>
          <p className="text-[15px] text-ink-2">Upload a PDF or DOCX, or paste your CV as text. You check what WERA read before it is saved.</p>
          <input type="file" accept=".pdf,.docx,.txt" aria-label="CV file" onChange={(e) => setFile(e.target.files?.[0])} className="text-[15px]" />
          <textarea
            aria-label="Or paste your CV"
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={6}
            className="border border-line bg-surface p-3 text-[15px]"
          />
          <Button onClick={readCv} busy={busy} disabled={!file && !text.trim()}>
            Read my CV
          </Button>
          {read ? (
            <div className="flex flex-col gap-3 border border-line bg-surface p-4">
              <p className="text-[15px]">
                WERA read <strong>{read.experience.length}</strong> role{read.experience.length === 1 ? "" : "s"} and{" "}
                <strong>{read.skills.length}</strong> skill{read.skills.length === 1 ? "" : "s"}.
              </p>
              <Button onClick={saveCv} busy={busy}>
                Save this CV and continue
              </Button>
            </div>
          ) : null}
        </section>
      ) : null}

      {step === "profile" ? (
        <section className="flex flex-col gap-4">
          <h1 className="text-[28px] font-bold tracking-[-0.02em]">Build your profile</h1>
          <p className="text-[15px] text-ink-2">
            WERA writes your search profile from your CV and your answers. You can change it later on the Jobs page.
          </p>
          {proposal ? (
            <div className="flex flex-col gap-3 border border-line bg-surface p-4">
              <p className="text-[15px]">
                <strong>{proposal.titles.length}</strong> target title{proposal.titles.length === 1 ? "" : "s"} and{" "}
                <strong>{proposal.skills.length}</strong> skill{proposal.skills.length === 1 ? "" : "s"}, searching{" "}
                {proposal.countries.length ? proposal.countries.map(countryName).join(", ") : "everywhere WERA covers"}.
              </p>
              <Button onClick={saveProfile} busy={busy}>
                Save my profile and find jobs
              </Button>
            </div>
          ) : (
            <Button onClick={buildProfile} busy={busy}>
              Build my profile
            </Button>
          )}
        </section>
      ) : null}
    </main>
  );
}
