"use client";

import { useId, useState } from "react";
import { api, ApiRequestError } from "../api";
import { pasteProblem } from "../fullAd";
import type { ScoredJob } from "../types";
import { Button } from "./Button";
import { Dialog } from "./Dialog";
import { Help, Label, Textarea } from "./Field";

/** 23 Nov (MATCH-04): the full ad for a job WERA has only a summary of — "Paste it" on a pack
 *  drafted from a summary, and the pack is redrafted from the ad. 6 Dec: the approve mode (an
 *  approve answered `FULL_AD_NEEDED`, with "Draft from the summary anyway") is gone; an approve
 *  drafts from the summary unasked and the Review banner leads here. */
export function FullAdDialog({
  open,
  job,
  onClose,
  onDone,
}: {
  open: boolean;
  job: { id: string; title: string; company: string };
  onClose: () => void;
  onDone: (job: ScoredJob) => void;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const boxId = useId();
  const helpId = useId();

  const send = async () => {
    const problem = pasteProblem(text);
    if (problem) return setError(problem);
    setBusy(true);
    setError(undefined);
    try {
      const out = await api.jobDescription(job.id, { text });
      setText("");
      onDone(out);
    } catch (err) {
      setError(err instanceof ApiRequestError || err instanceof Error ? err.message : "That didn't work.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Paste the full ad"
      description={`The pack for ${job.title} at ${job.company} is redrafted from it.`}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button busy={busy} disabled={busy} onClick={() => void send()}>
            Redraft from this ad
          </Button>
        </>
      }
    >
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
