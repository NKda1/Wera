import { describe, expect, it } from "vitest";
import { foundLine, withFound } from "./contactFound";

describe("contact found on an uploaded CV (6 Dec)", () => {
  const found = { email: "nygelkitheka@gmail.com", phone: "+44 7754 612636", location: "London, UK (now Geneva)" };

  it("reads as one line, leaving out what wasn't found", () => {
    expect(foundLine(found)).toBe("nygelkitheka@gmail.com · +44 7754 612636 · London, UK (now Geneva)");
    expect(foundLine({ email: "a@b.com" })).toBe("a@b.com");
    expect(foundLine(undefined)).toBe("");
    expect(foundLine({})).toBe("");
  });

  it("takes the CV's details, its place as the address, and keeps a stored one the CV doesn't give", () => {
    const stored = { email: "jordan.ellery@example.com", phone: "+44 7700 900123", address: "London" };
    expect(withFound(stored, found)).toEqual({ email: "nygelkitheka@gmail.com", phone: "+44 7754 612636", address: "London, UK (now Geneva)" });
    expect(withFound(stored, { email: "me@example.org" })).toEqual({ ...stored, email: "me@example.org" });
    expect(withFound(stored, undefined)).toBe(stored);
  });
});
