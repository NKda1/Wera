"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { api, ApiRequestError } from "@/lib/api";
import { foundLine, withFound } from "@/lib/contactFound";
import { readNote } from "@/lib/cvRead";
import { countryName } from "@/lib/regions";
import type { CvProposal, JobPreferences, PersonaOptions, PlaceOption, SearchProfile } from "@/lib/types";
import { Button } from "@/lib/ui/Button";
import { ContactFound } from "@/lib/ui/ContactFound";
import { useToast } from "@/lib/ui/Toast";

import { studyField, type StudyFieldId } from "@/lib/studyFields";
import type { RoleFamily } from "@/lib/types";
import { cn } from "@/lib/ui/cn";

import { MasterLetterCard } from "../cv/_components/MasterLetterCard";
import { DetailsStep } from "./_components/DetailsStep";
import { JobPreferencesForm } from "./_components/JobPreferencesForm";
import { RolesStep } from "./_components/RolesStep";
import { startFirstSearch } from "./_lib/firstSearch";
import { fromPersona, questionErrors, toPersona, unanswered } from "./_lib/persona";
import { nextStep, type Step, STEP_LABELS, STEPS } from "./_lib/steps";

// First run for a new account (30 Nov): import the CV, then build the profile from it. Since 1 Dec
// (PRF-07) it starts with the Job Type QA, which asks what kind of job the person wants and replaces
// the old "where" step: its countries question is the same picker. Every question can be skipped,
// and "Skip for now" saves nothing. The CV is read and checked before anything is saved; nothing is
// saved until the person says so at each step. 6 Dec: then the person's own cover letter, optional,
// which every pack's letter is adapted from; skipping it saves nothing and the gate never asks for it.
// 19 Dec (launch roadmap): key details → CV → letter → roles you fit → QA → profile. `field` is "What did
// you study?" from the landing page, carried through sign-up (`lib/studyFields.ts`).
export function OnboardingFlow({
  places,
  options,
  persona,
  field: initialField,
  start = "details",
}: {
  places: PlaceOption[];
  options: PersonaOptions;
  persona: JobPreferences | null;
  field?: StudyFieldId;
  /** Where a returning person picks up (`resumeStep`). */
  start?: Step;
}) {
  const router = useRouter();
  const toast = useToast();
  const [step, setStep] = useState<Step>(start);
  const [answers, setAnswers] = useState(() => fromPersona(persona));
  const [field, setField] = useState<StudyFieldId | undefined>(initialField);
  const [country, setCountry] = useState(() => fromPersona(persona).countries[0] ?? "");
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
      setStep(nextStep("qa"));
    });
  };

  // 19 Dec: the country from key details leads the QA's countries (kept if already there).
  const saveDetails = () => {
    if (country && !answers.countries.includes(country)) setAnswers({ ...answers, countries: [country, ...answers.countries] });
    setStep(nextStep("details"));
  };

  // 19 Dec: the ticked families are saved with the rest of the answers so far, so skipping the QA keeps them.
  const saveRoles = (families: RoleFamily[]) =>
    run(async () => {
      const next = { ...answers, families };
      setAnswers(next);
      const body = toPersona(next);
      if (!unanswered(body) || persona) await api.putPersona(body);
      setStep(nextStep("roles"));
    });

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
    // A div, not a second <main>: the shell already has the page's one main landmark (19 Dec).
    <div className="mx-auto flex max-w-2xl flex-col gap-8 py-10">
      {/* 19 Dec (launch look): numbered squares, the current one filled green. */}
      <ol className="flex flex-wrap gap-x-4 gap-y-2 text-small font-semibold text-ink-2" aria-label="Setup steps">
        {STEPS.map((s, i) => {
          const current = s === step;
          const done = STEPS.indexOf(step) > i;
          return (
            <li key={s} aria-current={current ? "step" : undefined} className={cn("flex items-center gap-2", current && "text-forest-900")}>
              <span
                className={cn(
                  "inline-flex size-6 items-center justify-center border-2 border-edge font-mono text-[12px]",
                  current ? "bg-accent text-white shadow-hard-sm" : done ? "bg-mint-100 text-forest-900" : "bg-surface",
                )}
                aria-hidden="true"
              >
                {i + 1}
              </span>
              {STEP_LABELS[s]}
            </li>
          );
        })}
      </ol>

      {error ? (
        <p role="alert" className="text-small text-red-700">
          {error}
        </p>
      ) : null}

      {step === "details" ? (
        <DetailsStep field={field} onField={setField} country={country} onCountry={setCountry} places={places} onContinue={saveDetails} />
      ) : null}

      {step === "roles" ? (
        <RolesStep options={options} field={studyField(field)} saved={answers.families} cvRoles={read?.cv.experience.length} onContinue={saveRoles} busy={busy} />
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
          <JobPreferencesForm value={answers} onChange={setAnswers} options={options} places={places} errors={answerErrors} hideFamilies />
          <div className="flex flex-wrap gap-3">
            <Button onClick={saveAnswers} busy={busy}>
              Continue
            </Button>
            <Button variant="ghost" onClick={() => setStep(nextStep("qa"))} disabled={busy}>
              Skip for now
            </Button>
          </div>
        </section>
      ) : null}

      {step === "cv" ? (
        <section className="flex flex-col gap-4">
          <h1 className="text-[28px] font-bold tracking-[-0.02em]">Add your CV</h1>
          <p className="text-[15px] text-ink-2">Upload a PDF or DOCX, or paste your CV as text. You check what WERA read before it is saved.</p>
          <input
            type="file"
            accept=".pdf,.docx,.txt"
            aria-label="CV file"
            onChange={(e) => setFile(e.target.files?.[0])}
            className="text-[15px] file:mr-3 file:min-h-11 file:border-2 file:border-edge file:bg-surface file:px-4 file:font-semibold file:shadow-hard-sm"
          />
          <textarea
            aria-label="Or paste your CV"
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={6}
            className="border-2 border-edge bg-surface p-3 text-[15px] focus:shadow-hard-sm-accent"
          />
          <Button onClick={readCv} busy={busy} disabled={!file && !text.trim()}>
            Read my CV
          </Button>
          {read ? (
            <div className="flex flex-col gap-3 border-2 border-edge bg-surface p-4 shadow-hard">
              <p className="text-[15px]">
                WERA read <strong>{read.cv.experience.length}</strong> role{read.cv.experience.length === 1 ? "" : "s"} and{" "}
                <strong>{read.cv.skills.length}</strong> skill{read.cv.skills.length === 1 ? "" : "s"}.
              </p>
              {readNote(read) ? (
                <p role="status" className="border-2 border-edge-amber bg-amber-50 px-3 py-2 text-small text-amber-700">
                  {readNote(read)}
                </p>
              ) : null}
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
            <div className="flex flex-col gap-3 border-2 border-edge bg-surface p-4 shadow-hard">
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
    </div>
  );
}
