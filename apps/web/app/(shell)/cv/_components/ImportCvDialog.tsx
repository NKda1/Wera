"use client";

import { Upload } from "lucide-react";
import { useRef, useState } from "react";
import YAML from "yaml";
import { api } from "@/lib/api";
import type { ImportedCv } from "@/lib/cvRead";
import { Button } from "@/lib/ui/Button";
import { Dialog } from "@/lib/ui/Dialog";
import { FieldError, Help, Label, Textarea } from "@/lib/ui/Field";

const ACCEPT = ".pdf,.docx,.yaml,.yml,.txt,.md";

/** Whether pasted text is a WERA export rather than a CV to read. Shape, not syntax: a CV
 *  pasted as prose can parse as YAML (one long scalar) without being one. */
function looksLikeWeraYaml(text: string): boolean {
  try {
    const doc = YAML.parse(text);
    return !!doc && typeof doc === "object" && "person" in doc && "version" in doc;
  } catch {
    return false;
  }
}

/** 6 Dec: hands back the proposal whole, the CV and the contact details found on it. The editor
 *  offers the contact beside the imported CV and saves it with the CV when the person keeps it. */
export function ImportCvDialog({ onClose, onImported }: { onClose: () => void; onImported: (proposal: ImportedCv) => void }) {
  const [text, setText] = useState("");
  const [chosen, setChosen] = useState<File>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);

  // WERA's own YAML is parsed directly; a PDF, DOCX or pasted CV is read by `cv_extract` in
  // code and only reaches a model when that declines (CV-09), which this can't know in advance
  // — hence "if it can't follow the layout" rather than a promise either way. Pasted YAML is
  // recognised rather than sent anywhere, so exporting and re-importing stays lossless.
  const pastedYaml = !chosen && text.trim() ? looksLikeWeraYaml(text) : false;
  const needsModel = chosen ? !/\.ya?ml$/i.test(chosen.name) : !!text.trim() && !pastedYaml;

  const run = async (go: () => Promise<ImportedCv>) => {
    setBusy(true);
    setError(undefined);
    try {
      onImported(await go());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't read that file.");
    } finally {
      setBusy(false);
    }
  };

  const submit = () =>
    run(() => (chosen ? api.uploadCv(chosen) : pastedYaml ? api.importCv(text).then((cv) => ({ cv })) : api.parseCv(text)));

  return (
    <Dialog
      open
      onClose={onClose}
      title="Import a master CV"
      description="Upload your CV as a PDF or DOCX, or load a WERA YAML file. You review everything before it is saved."
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={submit} busy={busy} disabled={!chosen && !text.trim()}>
            {busy && needsModel ? "Reading your CV…" : "Load for review"}
          </Button>
        </>
      }
    >
      <input
        ref={file}
        type="file"
        accept={ACCEPT}
        className="sr-only"
        aria-label="Choose a CV file"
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
          Choose a file
        </Button>
        {chosen ? (
          <span className="text-[14px] text-ink-2 [overflow-wrap:anywhere]">
            {chosen.name}{" "}
            <button type="button" className="font-semibold text-forest-700 underline underline-offset-2" onClick={() => setChosen(undefined)}>
              remove
            </button>
          </span>
        ) : (
          <span className="text-[14px] text-ink-2">PDF, DOCX, or a WERA .yaml file</span>
        )}
      </div>

      {chosen ? null : (
        <div className="mt-4">
          <Label htmlFor="cv-text">Or paste your CV</Label>
          <Textarea
            id="cv-text"
            rows={8}
            className="font-mono text-[13px]"
            value={text}
            onChange={(e) => setText(e.target.value)}
            invalid={!!error}
            spellCheck={false}
            placeholder="Paste the text of your CV, or WERA YAML."
          />
          <Help>Pasting is the way through when a PDF is a scan and has no text in it.</Help>
        </div>
      )}

      <FieldError>{error}</FieldError>

      {needsModel ? (
        <Help>
          WERA reads your roles, dates and skills from the document itself, which is instant and costs nothing. If it can&rsquo;t follow the
          layout it asks a model instead — a few seconds, and well under a penny. Either way you review everything before it is saved.
        </Help>
      ) : null}
    </Dialog>
  );
}
