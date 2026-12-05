// 4 Dec (M13): job ads translated on demand into the person's language. Pure helpers for the
// "Translate" toggle (`ui/TranslateToggle.tsx`) and the Settings language select.

import type { JobTranslationOut } from "./types";

/** The languages an ad can be translated into (`Settings.language`). */
export type AdLanguage = JobTranslationOut["to"];

/** The Settings select: each language in its own name. */
export const AD_LANGUAGES: { code: AdLanguage; label: string }[] = [
  { code: "en", label: "English" },
  { code: "de", label: "Deutsch" },
  { code: "fr", label: "Français" },
  { code: "es", label: "Español" },
];

/** Every language the agent can read an ad as (`normalise.detect_language`), in English. */
const NAMES: Record<string, string> = { en: "English", de: "German", fr: "French", es: "Spanish", nl: "Dutch", it: "Italian" };

export function languageName(code: string): string {
  return NAMES[code] ?? code.toUpperCase();
}

export function isAdLanguage(code: unknown): code is AdLanguage {
  return AD_LANGUAGES.some((l) => l.code === code);
}

/** Whether to offer "Translate": the ad's language is known and isn't the person's. */
export function offersTranslation(adLanguage: string | null | undefined, personLanguage: string | null | undefined): boolean {
  return !!adLanguage && isAdLanguage(personLanguage) && adLanguage !== personLanguage;
}

/** The toggle's words: "Written in German · Translate to English", and "Translated from German · Show original". */
export function toggleWords(adLanguage: string, personLanguage: AdLanguage, showing: boolean): { note: string; action: string } {
  return showing
    ? { note: `Translated from ${languageName(adLanguage)}`, action: "Show original" }
    : { note: `Written in ${languageName(adLanguage)}`, action: `Translate to ${languageName(personLanguage)}` };
}

/** A translation as plain text, for the Review ad panel: Markdown's links, emphasis and heading marks
 *  taken out and list items kept as "• ", as the agent's `ats.ad_text` shows the original. */
export function plainText(markdown: string): string {
  return markdown
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/^[ \t]{0,3}#{1,6}[ \t]+/gm, "")
    .replace(/^[ \t]*[-*+][ \t]+/gm, "• ")
    .replace(/(\*\*|__|\*|_|`)(?=\S)([^\n]*?\S)\1/g, "$2")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}
