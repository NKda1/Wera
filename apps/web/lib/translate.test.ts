// 4 Dec (M13): the "Translate" toggle's helpers.

import { describe, expect, it } from "vitest";
import { isAdLanguage, languageName, offersTranslation, plainText, toggleWords } from "./translate";

describe("offersTranslation", () => {
  it("offers it for an ad in another language", () => {
    expect(offersTranslation("de", "en")).toBe(true);
    expect(offersTranslation("en", "fr")).toBe(true);
    expect(offersTranslation("nl", "es")).toBe(true);
  });
  it("doesn't for an ad already in the person's language, or when either is unknown", () => {
    expect(offersTranslation("en", "en")).toBe(false);
    expect(offersTranslation(undefined, "en")).toBe(false);
    expect(offersTranslation("de", null)).toBe(false);
    expect(offersTranslation("de", "it")).toBe(false);
  });
});

describe("toggleWords", () => {
  it("names both languages", () => {
    expect(toggleWords("de", "en", false)).toEqual({ note: "Written in German", action: "Translate to English" });
    expect(toggleWords("fr", "es", true)).toEqual({ note: "Translated from French", action: "Show original" });
  });
  it("falls back to the code for a language without a name", () => {
    expect(languageName("pt")).toBe("PT");
    expect(isAdLanguage("pt")).toBe(false);
  });
});

describe("plainText", () => {
  it("takes Markdown's marks out and keeps lists as bullets", () => {
    const md = "## About us\n\nWe build **great** things at [Acme](https://acme.example).\n\n- Python\n* Django\n\n\n\nApply `now`.";
    expect(plainText(md)).toBe("About us\n\nWe build great things at Acme.\n\n• Python\n• Django\n\nApply now.");
  });
  it("leaves numbers and gender markers alone", () => {
    expect(plainText("Entwickler (m/w/d), 55.000 € * 12")).toBe("Entwickler (m/w/d), 55.000 € * 12");
  });
});
