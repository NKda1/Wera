"use client";

import { useId, useState } from "react";
import { api, ApiRequestError } from "../api";
import { pasteProblem } from "../fullAd";
import { plainText } from "../translate";
import type { ScoredJob } from "../types";
import { Button } from "./Button";
import { Dialog } from "./Dialog";
import { Help, Label, Textarea } from "./Field";
import { TranslateToggle } from "./TranslateToggle";

/** 23 Nov (MATCH-04): the full ad for a job WERA has only a summary of.
 *
 *  `approve` — an approve answered `FULL_AD_NEEDED`: the summary, a box to paste the ad, and "Draft
 *  from the summary anyway". Either approves. `redraft` — "Paste it" on a pack drafted from a
 *  summary: the box alone, and the pack is redrafted from the ad. */
export function FullAdDialog({
  open,
  mode,
  job,
  summary,
  onClose,
  onDone,
}: {
  open: boolean;
  mode: "approve" | "redraft";
  /** `language` (4 Dec, M13): the ad's, so a summary in another language offers "Translate". */
  job: { id: string; title: string; company: string; language?: string };
  summary?: string | null;
  onClose: () => void;
  onDone: (job: ScoredJob, how: "pasted" | "anyway") => void;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState<"pasted" | "anyway">();
  const [error, setError] = useState<string>();
  const boxId = useId();
  const helpId = useId();

  const send = async (how: "pasted" | "anyway") => {
    if (how === "pasted") {
      const problem = pasteProblem(text);
      if (problem) return setError(problem);
    }
    setBusy(how);
    setError(undefined);
    try {
      const out = await api.jobDescription(job.id, how === "pasted" ? { text } : { anyway: true });
      setText("");
      onDone(out, how);
    } catch (err) {
      setError(err instanceof ApiRequestError || err instanceof Error ? err.message : "That didn't work.");
    } finally {
      setBusy(undefined);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={mode === "approve" ? "WERA has only a summary of this ad" : "Paste the full ad"}
      description={
        mode === "approve"
          ? `It couldn't find ${job.company}'s own ad for ${job.title}. A pack drafted from a summary has little to tailor your CV to.`
          : `The pack for ${job.title} at ${job.company} is redrafted from it.`
      }
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          {mode === "approve" ? (
            <Button variant="secondary" busy={busy === "anyway"} disabled={!!busy} onClick={() => void send("anyway")}>
              Draft from the summary anyway
            </Button>
          ) : null}
          <Button busy={busy === "pasted"} disabled={!!busy} onClick={() => void send("pasted")}>
            {mode === "approve" ? "Approve with this ad" : "Redraft from this ad"}
          </Button>
        </>
      }
    >
      {mode === "approve" && summary ? (
        <figure className="mb-4">
          <figcaption className="text-small font-semibold text-ink-2">What WERA has ({summary.length} characters)</figcaption>
          <div className="mt-1">
            <TranslateToggle jobId={job.id} language={job.language}>
              {(translated) => (
                <blockquote className={`border-l-2 border-line pl-3 text-[14px] text-ink-2${translated ? " whitespace-pre-wrap" : ""}`}>
                  {translated ? plainText(translated) : summary}
                </blockquote>
              )}
            </TranslateToggle>
          </div>
        </figure>
      ) : null}
      <Label htmlFor={boxId}>The full ad</Label>
      <Textarea
        id={boxId}
        value={text}
        onChange={(e) => setText(e.target.value)}
        rows={10}
        aria-describedby={helpId}
        invalid={!!error}
        placeholder="Copy the whole ad from the employer's page, from the title to how to apply."
      />
      <Help id={helpId}>WERA keeps it as the job&apos;s description, scores the job on it again and drafts from it.</Help>
      {error ? (
        <p role="alert" className="mt-2 text-small text-red-700">
          {error}
        </p>
      ) : null}
    </Dialog>
  );
}
