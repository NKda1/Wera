"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { api } from "@/lib/api";
import { countriesByRegion, countryName } from "@/lib/regions";
import type { MasterCV, SearchProfile, SiteOption } from "@/lib/types";
import { Button } from "@/lib/ui/Button";

type Step = "cv" | "where" | "profile";

// First run for a new account (30 Nov): import the CV, choose the countries to look in, then build the
// profile from the CV. The CV is read and checked before anything is saved; nothing is saved until the
// person says so at each step.
export function OnboardingFlow({ sites }: { sites: SiteOption[] }) {
  const router = useRouter();
  const [step, setStep] = useState<Step>("cv");
  const [text, setText] = useState("");
  const [file, setFile] = useState<File>();
  const [read, setRead] = useState<MasterCV>();
  const [countries, setCountries] = useState<string[]>([]);
  const [proposal, setProposal] = useState<SearchProfile>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);

  const run = async (go: () => Promise<void>) => {
    setBusy(true);
    setError(undefined);
    try {
      await go();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  };

  const toggle = (code: string) =>
    setCountries((chosen) => (chosen.includes(code) ? chosen.filter((c) => c !== code) : [...chosen, code]));

  const readCv = () =>
    run(async () => {
      const cv = file ? await api.uploadCv(file) : await api.parseCv(text);
      setRead(cv);
    });

  const saveCv = () =>
    run(async () => {
      if (!read) return;
      await api.putCv(read, { replace: true, fresh: false });
      setStep("where");
    });

  const buildProfile = () =>
    run(async () => {
      const result = await api.generateProfile();
      setProposal(result.proposed);
    });

  const saveProfile = () =>
    run(async () => {
      if (!proposal) return;
      await api.putProfile({ ...proposal, countries });
      router.replace("/jobs");
      router.refresh();
    });

  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-8 py-10">
      <ol className="flex gap-4 text-small font-semibold text-ink-2" aria-label="Setup steps">
        {(["cv", "where", "profile"] as Step[]).map((s, i) => (
          <li key={s} aria-current={s === step ? "step" : undefined} className={s === step ? "text-forest-900" : undefined}>
            {i + 1}. {s === "cv" ? "Your CV" : s === "where" ? "Where to look" : "Your profile"}
          </li>
        ))}
      </ol>

      {error ? (
        <p role="alert" className="text-small text-red-700">
          {error}
        </p>
      ) : null}

      {step === "cv" ? (
        <section className="flex flex-col gap-4">
          <h1 className="text-[28px] font-bold tracking-[-0.02em]">Start with your CV</h1>
          <p className="text-[15px] text-ink-2">Upload a PDF or DOCX, or paste your CV as text. You check what WERA read before it is saved.</p>
          <input type="file" accept=".pdf,.docx,.txt" onChange={(e) => setFile(e.target.files?.[0])} className="text-[15px]" />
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

      {step === "where" ? (
        <section className="flex flex-col gap-4">
          <h1 className="text-[28px] font-bold tracking-[-0.02em]">Where are you looking for work?</h1>
          <p className="text-[15px] text-ink-2">
            Pick the countries to search. Leave them all empty and WERA searches everywhere it covers.
          </p>
          {countriesByRegion(sites).map((group) => (
            <fieldset key={group.region} className="flex flex-col gap-2">
              <legend className="text-small font-semibold">{group.region}</legend>
              <div className="flex flex-wrap gap-2">
                {group.codes.map((code) => (
                  <label key={code} className="flex min-h-11 items-center gap-2 border border-line bg-surface px-3">
                    <input type="checkbox" checked={countries.includes(code)} onChange={() => toggle(code)} />
                    {countryName(code)}
                  </label>
                ))}
              </div>
            </fieldset>
          ))}
          <Button onClick={() => setStep("profile")}>Continue</Button>
        </section>
      ) : null}

      {step === "profile" ? (
        <section className="flex flex-col gap-4">
          <h1 className="text-[28px] font-bold tracking-[-0.02em]">Build your profile</h1>
          <p className="text-[15px] text-ink-2">WERA writes your search profile from your CV. You can change it later in Settings.</p>
          {proposal ? (
            <div className="flex flex-col gap-3 border border-line bg-surface p-4">
              <p className="text-[15px]">
                <strong>{proposal.titles.length}</strong> target title{proposal.titles.length === 1 ? "" : "s"} and{" "}
                <strong>{proposal.skills.length}</strong> skill{proposal.skills.length === 1 ? "" : "s"}, searching{" "}
                {countries.length ? countries.map(countryName).join(", ") : "everywhere WERA covers"}.
              </p>
              <Button onClick={saveProfile} busy={busy}>
                Save my profile and find jobs
              </Button>
            </div>
          ) : (
            <Button onClick={buildProfile} busy={busy}>
              Build my profile from my CV
            </Button>
          )}
        </section>
      ) : null}
    </main>
  );
}
