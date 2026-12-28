"use client";

import { Upload } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { api } from "@/lib/api";
import { editParagraph, LETTER_ACCEPT, letterDigest, letterReady, removeParagraph } from "@/lib/letter";
import type { Bullet, MasterLetter } from "@/lib/types";
import { Button } from "@/lib/ui/Button";
import { FieldError, Help, Label, Textarea } from "@/lib/ui/Field";
import { IconButton } from "./fields";

/**
 * 6 Dec: the master cover letter — the person's own, which every pack's letter is adapted from so it
 * sounds like them. Optional and recommended. Upload or paste a letter; the agent takes the date,
 * addresses, greeting, sign-off and contact lines off in code and hands back the body paragraphs,
 * which the person checks (edit, remove) before anything is saved. Once saved, it shows them with
 * Replace and Remove.
 *
 * On the Master CV page and as an optional onboarding step. It loads its own letter unless given
 * one, and `onSaved` hears every save and removal (onboarding moves on with it).
 */
export function MasterLetterCard({
  initial,
  onSaved,
  framed = true,
}: {
  initial?: MasterLetter | null;
  onSaved?: (letter: MasterLetter | null) => void;
  framed?: boolean;
}) {
  const [saved, setSaved] = useState<MasterLetter | null | undefined>(initial);
  const [draft, setDraft] = useState<Bullet[] | null>(null);
  const [replacing, setReplacing] = useState(false);
  const [text, setText] = useState("");
  const [chosen, setChosen] = useState<File>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const ids = useId();

  useEffect(() => {
    if (initial !== undefined) return;
    let live = true;
    api
      .getMasterLetter()
      .then((l) => live && setSaved(l))
      .catch((e: unknown) => live && (setSaved(null), setError(e instanceof Error ? e.message : "Couldn't load your cover letter.")));
    return () => {
      live = false;
    };
  }, [initial]);

  const run = async (go: () => Promise<void>) => {
    setBusy(true);
    setError(undefined);
    try {
      await go();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  };

  const read = () =>
    run(async () => {
      const proposal = chosen ? await api.uploadMasterLetter(chosen) : await api.parseMasterLetter(text);
      setDraft(proposal.paragraphs);
    });

  const save = () =>
    run(async () => {
      if (!draft) return;
      const letter = await api.putMasterLetter(draft);
      setSaved(letter);
      setDraft(null);
      setReplacing(false);
      setText("");
      setChosen(undefined);
      onSaved?.(letter);
    });

  const remove = () =>
    run(async () => {
      await api.deleteMasterLetter();
      setSaved(null);
      setDraft(null);
      setReplacing(false);
      onSaved?.(null);
    });

  const ready = draft ? letterReady(draft) : null;
  const choosing = !draft && (replacing || saved === null);

  const body = (
    <>
      {/* 19 Dec: onboarding gives the step its own heading and the same sentence, so unframed shows only
          what's saved. */}
      {framed ? (
        <>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <h2 id={`${ids}-title`} className="text-[18px] font-bold tracking-[-0.01em]">
              Master cover letter
            </h2>
            <span className="rounded-none bg-mint-100 px-2 py-0.5 text-small font-semibold text-forest-900">Optional · recommended</span>
            {saved ? <span className="ml-auto text-small text-ink-2">{letterDigest(saved)}</span> : null}
          </div>
          <p className="mt-1 text-small text-ink-2">
            WERA adapts every cover letter from yours, so they sound like you: your voice and your story, with the company, the role and the
            CV lines that best answer each ad swapped in. Without one, letters are written from your CV alone.
          </p>
        </>
      ) : saved ? (
        <p className="text-small text-ink-2">{letterDigest(saved)}</p>
      ) : null}

      {saved === undefined ? <p className="mt-4 text-small text-ink-2">Loading…</p> : null}

      {choosing ? (
        <div className="mt-4 flex flex-col gap-3">
          <input
            ref={file}
            type="file"
            accept={LETTER_ACCEPT}
            className="sr-only"
            aria-label="Choose a cover letter file"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (!f) return;
              setChosen(f);
              setText("");
              setError(undefined);
            }}
          />
          <div className="flex flex-wrap items-center gap-3">
            <Button variant="secondary" onClick={() => file.current?.click()}>
              <Upload className="size-4" aria-hidden="true" />
              Upload a letter
            </Button>
            {chosen ? (
              <span className="text-[14px] text-ink-2 [overflow-wrap:anywhere]">
                {chosen.name}{" "}
                <button type="button" className="font-semibold text-forest-700 underline underline-offset-2" onClick={() => setChosen(undefined)}>
                  remove
                </button>
              </span>
            ) : (
              <span className="text-[14px] text-ink-2">PDF, DOCX or text</span>
            )}
          </div>
          {chosen ? null : (
            <div>
              <Label htmlFor={`${ids}-paste`}>Or paste a letter you&rsquo;ve written</Label>
              <Textarea id={`${ids}-paste`} rows={6} value={text} onChange={(e) => setText(e.target.value)} invalid={!!error} />
              <Help>Any letter you&rsquo;re happy with. The greeting, sign-off and contact details are taken off; you check the rest.</Help>
            </div>
          )}
          <div className="flex flex-wrap gap-3">
            <Button onClick={read} busy={busy} disabled={!chosen && !text.trim()}>
              Read my letter
            </Button>
            {replacing ? (
              <Button variant="ghost" onClick={() => setReplacing(false)} disabled={busy}>
                Cancel
              </Button>
            ) : null}
          </div>
        </div>
      ) : null}

      {draft ? (
        <div className="mt-4 flex flex-col gap-3">
          <p className="text-small text-ink-2">
            This is what WERA read as your letter&rsquo;s body. Edit or remove any paragraph, then save.
          </p>
          <ol className="flex flex-col gap-3">
            {draft.map((p, i) => (
              <li key={p.id} className="flex items-start gap-2">
                <Textarea
                  aria-label={`Paragraph ${i + 1}`}
                  rows={Math.min(8, Math.max(3, Math.ceil(p.text.length / 90)))}
                  value={p.text}
                  onChange={(e) => setDraft(editParagraph(draft, i, e.target.value))}
                />
                <IconButton label={`Remove paragraph ${i + 1}`} onClick={() => setDraft(removeParagraph(draft, i))} />
              </li>
            ))}
          </ol>
          {ready?.message ? <p className={ready.ok ? "text-small text-ink-2" : "text-small text-amber-700"}>{ready.message}</p> : null}
          <div className="flex flex-wrap gap-3">
            <Button onClick={save} busy={busy} disabled={!ready?.ok}>
              Save my letter
            </Button>
            <Button variant="ghost" onClick={() => setDraft(null)} disabled={busy}>
              Discard
            </Button>
          </div>
        </div>
      ) : null}

      {saved && !draft && !replacing ? (
        <div className="mt-4 flex flex-col gap-3">
          <div className="flex flex-col gap-2 border-l-2 border-mint-200 pl-4 text-[15px] leading-relaxed">
            {saved.paragraphs.map((p) => (
              <p key={p.id}>{p.text}</p>
            ))}
          </div>
          <div className="flex flex-wrap gap-3">
            <Button variant="secondary" onClick={() => setDraft(saved.paragraphs)} disabled={busy}>
              Edit
            </Button>
            <Button variant="secondary" onClick={() => setReplacing(true)} disabled={busy}>
              Replace
            </Button>
            <Button variant="danger" onClick={remove} busy={busy}>
              Remove
            </Button>
          </div>
        </div>
      ) : null}

      <FieldError>{error}</FieldError>
    </>
  );

  return framed ? (
    <section id="master-letter" aria-labelledby={`${ids}-title`} className="scroll-mt-32 border-2 border-edge bg-surface shadow-hard-lg px-5 py-4 sm:px-6 lg:scroll-mt-6">
      {body}
    </section>
  ) : (
    <section id="master-letter" aria-label="Master cover letter">
      {body}
    </section>
  );
}
