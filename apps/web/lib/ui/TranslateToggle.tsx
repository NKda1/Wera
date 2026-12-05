"use client";

import { useEffect, useState, type ReactNode } from "react";
import { api, ApiRequestError } from "../api";
import { isAdLanguage, offersTranslation, toggleWords, type AdLanguage } from "../translate";

/**
 * 4 Dec (M13): a job ad in the person's language, on their click. "Written in German · Translate to
 * English" above the ad; once translated, "Translated from German · Show original". The translation
 * is one fast-tier call the agent keeps until the post changes, and kept here for the visit too, so
 * opening the ad again costs nothing. Scoring, keywords and packs keep reading the original.
 *
 * The person's language (Settings → "Language for job ads") is read once per visit, or given.
 */

// The person's language, read once a visit from `GET /api/settings` (the ads are on screens that
// don't load the settings themselves). Settings calls `rememberLanguage` when it saves a new one.
let personLanguage: Promise<AdLanguage | null> | null = null;
// Translations made on this visit, by job and language.
const made = new Map<string, string>();

export function rememberLanguage(code: AdLanguage): void {
  personLanguage = Promise.resolve(code);
}

function loadPersonLanguage(): Promise<AdLanguage | null> {
  personLanguage ??= fetch("/api/settings", { cache: "no-store" })
    .then((r) => (r.ok ? r.json() : null))
    .then((s: { language?: unknown } | null) => {
      const code = s?.language;
      return isAdLanguage(code) ? code : null;
    })
    .catch(() => null)
    .then((code) => {
      if (code === null) personLanguage = null; // asked again on the next ad, not given up on
      return code;
    });
  return personLanguage;
}

/** The toggle's bar (null when there is nothing to offer) and the translation while it is shown. */
export function useAdTranslation({
  jobId,
  language,
  personLanguage: given,
}: {
  jobId?: string | null;
  language?: string | null;
  personLanguage?: AdLanguage;
}): { bar: ReactNode; translated: string | null } {
  const [target, setTarget] = useState<AdLanguage | null>(given ?? null);
  const [text, setText] = useState<string | null>(null);
  const [showing, setShowing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [same, setSame] = useState(false);

  useEffect(() => {
    if (given) return setTarget(given);
    let live = true;
    void loadPersonLanguage().then((code) => live && setTarget(code));
    return () => {
      live = false;
    };
  }, [given]);

  if (!jobId || !language || !target || same || !offersTranslation(language, target)) return { bar: null, translated: null };

  const key = `${jobId}:${target}`;
  const translate = async () => {
    const kept = text ?? made.get(key);
    if (kept) {
      setText(kept);
      return setShowing(true);
    }
    setBusy(true);
    setError(undefined);
    try {
      const out = await api.translateJob(jobId, target);
      made.set(key, out.text);
      setText(out.text);
      setShowing(true);
    } catch (e) {
      // The agent read the ad again and found it already in this language: nothing to offer.
      if (e instanceof ApiRequestError && e.code === "SAME_LANGUAGE") setSame(true);
      else setError(e instanceof Error ? e.message : "Couldn't translate this ad.");
    } finally {
      setBusy(false);
    }
  };

  const words = toggleWords(language, target, showing);
  const bar = (
    <div className="mb-3 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-small text-ink-2">
      <span>{words.note} ·</span>
      <button
        type="button"
        onClick={showing ? () => setShowing(false) : () => void translate()}
        disabled={busy}
        aria-pressed={showing}
        className="inline-flex min-h-8 items-center font-semibold text-forest-700 underline underline-offset-2 hover:text-forest-900 disabled:opacity-60 pointer-coarse:min-h-11"
      >
        {busy ? "Translating…" : words.action}
      </button>
      {busy ? (
        <span className="sr-only" role="status">
          Translating the ad
        </span>
      ) : null}
      {error ? (
        <span role="alert" className="basis-full text-amber-700">
          {error}
        </span>
      ) : null}
    </div>
  );
  return { bar, translated: showing ? text : null };
}

/** The bar above `children`, which are given the translation while it is shown (else null). */
export function TranslateToggle({
  jobId,
  language,
  personLanguage,
  children,
}: {
  jobId?: string | null;
  language?: string | null;
  personLanguage?: AdLanguage;
  children: (translated: string | null) => ReactNode;
}) {
  const { bar, translated } = useAdTranslation({ jobId, language, personLanguage });
  return (
    <>
      {bar}
      {children(translated)}
    </>
  );
}
