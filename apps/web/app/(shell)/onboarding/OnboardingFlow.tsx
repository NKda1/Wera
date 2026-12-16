"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { api, ApiRequestError } from "@/lib/api";
import { foundLine, withFound } from "@/lib/contactFound";
import { countryName } from "@/lib/regions";
import type { CvProposal, JobPreferences, PersonaOptions, SearchProfile, SiteOption } from "@/lib/types";
import { Button } from "@/lib/ui/Button";
import { ContactFound } from "@/lib/ui/ContactFound";
import { useToast } from "@/lib/ui/Toast";

import { MasterLetterCard } from "../cv/_components/MasterLetterCard";
import { JobPreferencesForm } from "./_components/JobPreferencesForm";
import { startFirstSearch } from "./_lib/firstSearch";
import { fromPersona, questionErrors, toPersona, unanswered } from "./_lib/persona";
import { nextStep, type Step, STEP_LABELS, STEPS } from "./_lib/steps";

// First run for a new account (30 Nov): import the CV, then build the profile from it. Since 1 Dec
// (PRF-07) it starts with the Job Type QA, which asks what kind of job the person wants and replaces
// the old "where" step: its countries question is the same picker. Every question can be skipped,
// and "Skip for now" saves nothing. The CV is read and checked before anything is saved; nothing is
// saved until the person says so at each step. 6 Dec: then the person's own cover letter, optional,
// which every pack's letter is adapted from; skipping it saves nothing and the gate never asks for it.
export function OnboardingFlow({ sites, options, persona }: { sites: SiteOption[]; options: PersonaOptions; persona: JobPreferences | null }) {
  const router = useRouter();
  const toast = useToast();
  const [step, setStep] = useState<Step>("qa");
  const [answers, setAnswers] = useState(() => fromPersona(persona));
  const [answerErrors, setAnswerErrors] = useState<Record<string, string>>({});
  const [text, setText] = useState("");
  const [file, setFile] = useState<File>();
  const [read, setRead] = useState<CvProposal>();
  // 6 Dec: keep the contact details found on the CV (ticked unless the person unticks it).
  const [useFound, setUseFound] = useState(true);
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
      setRead(file ? await api.uploadCv(file) : await api.parseCv(text));
      setUseFound(true);
    });

  const saveCv = () =>
    run(async () => {
      if (!read) return;
      await api.putCv(read.cv, { replace: true, fresh: false });
      // After the CV, as the editor saves them: the stored contact with what the CV gave in its place.
      if (useFound && foundLine(read.contact)) await api.putContact(withFound(await api.getContact(), read.contact));
      setStep(nextStep("cv"));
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
      const saved = await api.putProfile(proposal);
      // 15 Dec (M46): the first search starts here, so /jobs opens on its progress rather than an empty
      // list and a button to find. Not if one is already running; a search that can't start is a note.
      const first = await startFirstSearch(saved, api.startRun);
      if (first.started === false && first.message) {
        toast({ tone: "attention", message: `${first.message} Start a search from Jobs when you're ready.` });
      }
      router.replace("/jobs");
      router.refresh();
    });

  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-8 py-10">
      <ol className="flex flex-wrap gap-4 text-small font-semibold text-ink-2" aria-label="Setup steps">
        {STEPS.map((s, i) => (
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
                WERA read <strong>{read.cv.experience.length}</strong> role{read.cv.experience.length === 1 ? "" : "s"} and{" "}
                <strong>{read.cv.skills.length}</strong> skill{read.cv.skills.length === 1 ? "" : "s"}.
              </p>
              <ContactFound found={read.contact} use={useFound} onUse={setUseFound} />
              <Button onClick={saveCv} busy={busy}>
                Save this CV and continue
              </Button>
            </div>
          ) : null}
        </section>
      ) : null}

      {step === "letter" ? (
        <section className="flex flex-col gap-4">
          <h1 className="text-[28px] font-bold tracking-[-0.02em]">Add a cover letter you&rsquo;ve written</h1>
          <p className="text-[15px] text-ink-2">
            Optional, and worth it: WERA adapts every cover letter from yours, so they read like you wrote them. You can add or change it
            later on the Master CV page.
          </p>
          <MasterLetterCard framed={false} onSaved={(letter) => letter && setStep(nextStep("letter"))} />
          <div className="flex flex-wrap gap-3">
            <Button variant="ghost" onClick={() => setStep(nextStep("letter"))} disabled={busy}>
              Skip for now
            </Button>
          </div>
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
