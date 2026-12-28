import { describe, expect, it } from "vitest";
import { attribution, displayCase, employerLine, foldCountryLists, formatClosing, formatLocation, formatEvergreen, formatLiveness, formatOrigin, formatPostedAge, formatTime, inNewView, isNew, allowanceParts, previewLabel, previewReadMessage, previewsLeft, previewSource, locationTitle, roleDates, selectedPreviews, sortPreviews, upskillAnchor } from "./format";

describe("new jobs (SRCH-25)", () => {
  const foundBy = { runId: "run-7", channel: "board_search" as const, at: "2026-11-11T08:00:00Z" };

  it("is new until the person opens it", () => {
    expect(isNew({ foundBy })).toBe(true);
    expect(isNew({ foundBy, seenAt: "2026-11-11T09:00:00Z" })).toBe(false);
  });

  it("never calls a job from before tagging new", () => {
    expect(isNew({})).toBe(false);
  });

  // In the reader's own time zone, as the card shows it.
  const at = formatTime(foundBy.at);

  it("names where it came from and when, to the minute", () => {
    expect(formatOrigin({ foundBy })).toBe(`Search 11 Nov, ${at}`);
    expect(formatOrigin({ foundBy: { ...foundBy, channel: "email_alert" } })).toBe(`Email 11 Nov, ${at}`);
    expect(formatOrigin({ foundBy: { ...foundBy, channel: "watchlist" } })).toBe(`Employer feed 11 Nov, ${at}`);
    expect(formatOrigin({})).toBe("");
  });

  it("names the job API that found it (SRCH-31)", () => {
    expect(formatOrigin({ foundBy, via: "reed" })).toBe(`Search 11 Nov, ${at} · via Reed`);
    expect(formatOrigin({ foundBy, via: "adzuna" })).toBe(`Search 11 Nov, ${at} · via Adzuna`);
    expect(formatOrigin({ foundBy, via: "himalayas" })).toBe(`Search 11 Nov, ${at} · via Himalayas`);
    expect(formatOrigin({ foundBy, via: "arbeitnow" })).toBe(`Search 11 Nov, ${at} · via Arbeitnow`);
    expect(formatOrigin({ foundBy, via: "jooble" })).toBe(`Search 11 Nov, ${at} · via Jooble`);
  });

  // Their terms: a visible link to the job on Himalayas (or himalayas.app), and Adzuna's name linked.
  it("credits Himalayas with a link to the job's page there, and Adzuna with its home page", () => {
    const page = "https://himalayas.app/companies/acme/jobs/junior-analyst";
    expect(attribution({ via: "himalayas", viaUrl: page })).toEqual({ label: "Jobs by Himalayas", href: page });
    expect(attribution({ via: "himalayas" })).toEqual({ label: "Jobs by Himalayas", href: "https://himalayas.app" });
    expect(attribution({ via: "adzuna" })).toEqual({ label: "Jobs by Adzuna", href: "https://www.adzuna.co.uk" });
    expect(attribution({ via: "reed" })).toBeNull();
    // 22 Nov: no attribution rule found for Jooble (its terms aren't reviewed yet).
    expect(attribution({ via: "jooble" })).toBeNull();
    expect(attribution({})).toBeNull();
  });
});

describe("posted age", () => {
  it("says when the source gave no date (SRCH-24)", () => {
    expect(formatPostedAge({ postedPrecision: "unknown" })).toBe("posting date not given");
  });

  it("always says it is the posting date, so it never reads as when WERA found the job (20 Dec)", () => {
    // The beta: "about 2 weeks ago" sat beside "Search 19 Dec … 15 hours ago" and read as when it was searched.
    const now = new Date("2026-12-20T12:00:00Z");
    expect(formatPostedAge({ postedAt: "2026-12-06", postedPrecision: "approximate" }, now)).toBe("posted about 2 weeks ago");
    expect(formatPostedAge({ postedAt: "2026-12-17T09:00:00Z", postedPrecision: "exact" }, now)).toMatch(/^posted 3 days ago$/);
    expect(formatPostedAge({ postedAt: "2026-12-20T10:00:00Z", postedPrecision: "approximate" }, now)).toBe("posted today (approx.)");
    expect(formatPostedAge({ postedAt: "2026-12-19T10:00:00Z", postedPrecision: "approximate" }, now)).toBe("posted yesterday (approx.)");
  });
});

describe("upskill anchors (UPSK-04)", () => {
  it("are the same for the same skill however it is punctuated", () => {
    expect(upskillAnchor("CI/CD")).toBe("skill-ci-cd");
    expect(upskillAnchor("C# / .NET")).toBe("skill-c-net");
    expect(upskillAnchor("Google Cloud Platform")).toBe("skill-google-cloud-platform");
  });
});

describe("stale jobs (LIFE-02…04)", () => {
  const now = new Date("2026-11-14T12:00:00Z");
  it("says when applications close", () => {
    expect(formatClosing({ closesAt: "2026-11-14" }, now)).toBe("closes today");
    expect(formatClosing({ closesAt: "2026-11-17" }, now)).toBe("closes in 3 days");
    expect(formatClosing({ closesAt: "2026-11-10" }, now)).toBe("");
    expect(formatClosing({}, now)).toBe("");
  });
  it("says why a job is on the possibly-closed list, and flags a standing advert", () => {
    expect(formatLiveness({ liveness: "unverified", possiblyClosed: true }, now)).toBe("not confirmed open in over a week");
    expect(formatEvergreen({ evergreen: true })).toMatch(/standing advert/);
  });
});

describe("displayCase", () => {
  it.each([
    ["ELEANOR VANCE", false, "Eleanor Vance"],
    ["SEAN O'BRIEN", false, "Sean O'Brien"],
    ["NATIONAL BANK OF CANADA", true, "National Bank of Canada"],
    ["HSBC UK", true, "HSBC UK"],
    ["AECOM", true, "AECOM"],
    ["McLean Capital", true, "McLean Capital"],
  ])("%s", (raw, brand, shown) => {
    expect(displayCase(raw, { brand })).toBe(shown);
  });
});

describe("previews (21 Nov)", () => {
  it("labels a match by the agent's cut-offs, never as a number", () => {
    const cut = { strong: 0.8, good: 0.72 };
    expect(previewLabel(0.91, cut)).toEqual({ id: "strong", label: "Strong match" });
    expect(previewLabel(0.8, cut).id).toBe("strong");
    expect(previewLabel(0.75, cut).id).toBe("good");
    expect(previewLabel(0.5, cut).id).toBe("possible");
    expect(previewLabel(undefined, cut).id).toBe("possible");
    expect(previewLabel(0.75, { strong: 0.7, good: 0.6 }).id).toBe("strong");
  });

  it("names the employer and the job API that found it", () => {
    expect(previewSource({ company: "Larkspur Payments", via: "adzuna" })).toBe("Larkspur Payments · via Adzuna");
    expect(previewSource({ company: "Citi", postedBy: "eFinancialCareers", via: "careerjet" })).toBe("Citi (posted by eFinancialCareers) · via Careerjet");
    expect(previewSource({ company: "eFinancialCareers", via: "reed", employerNamed: false })).toBe("Employer not named (posted by eFinancialCareers) · via Reed");
  });

  // 22 Nov: a link the hunter found names the site it was on, and an employer only when something
  // named one — its address (a Greenhouse tenant), its text, or an aggregator's title.
  it("says where a hunted link was found, and never a board as the employer", () => {
    const foundOn = { site: "Totaljobs", kind: "posting" as const, employerKnown: false };
    expect(previewSource({ company: "Totaljobs", foundOn, employerNamed: false })).toBe("Found on Totaljobs");
    expect(previewSource({ company: "Acmerobotics", foundOn: { ...foundOn, site: "Built In London", employerKnown: true }, employerNamed: true })).toBe(
      "Acmerobotics · found on Built In London",
    );
    expect(previewSource({ company: "Acme Robotics", foundOn: { site: "beBee", kind: "copy", employerKnown: true } })).toBe("Acme Robotics · found on beBee");
  });

  it("orders best match first, then newest", () => {
    const jobs = [
      { id: "a", previewMatch: 0.7, postedAt: "2026-11-20" },
      { id: "b", previewMatch: 0.9, postedAt: "2026-11-01" },
      { id: "c", previewMatch: 0.7, postedAt: "2026-11-21" },
      { id: "d", postedAt: "2026-11-22" },
    ];
    expect(sortPreviews(jobs).map((j) => j.id)).toEqual(["b", "c", "a", "d"]);
  });
});

describe("previewsLeft (21 Nov)", () => {
  const listed = [{ id: "a" }, { id: "b" }, { id: "c" }];
  it("takes dismissed previews off the agent's total", () => {
    expect(previewsLeft(3, listed, new Set())).toBe(3);
    expect(previewsLeft(3, listed, new Set(["a"]))).toBe(2);
    expect(previewsLeft(120, listed, new Set(["a", "b"]))).toBe(118);
  });
  it("does not take one off twice once the page has refreshed without it", () => {
    // `a` was read, the refresh dropped it from both the list and the total.
    expect(previewsLeft(119, [{ id: "b" }, { id: "c" }], new Set(["a"]))).toBe(119);
    expect(previewsLeft(2, [{ id: "b" }, { id: "c" }], new Set(["a"]))).toBe(2);
  });
  it("never goes below zero", () => {
    expect(previewsLeft(1, listed, new Set(["a", "b", "c"]))).toBe(0);
  });
});

describe("allowanceParts (H4, 21 Nov)", () => {
  it("says what is left of both allowances", () => {
    expect(allowanceParts({ googleSearchesLeftToday: 41, googleSearchesPerDay: 80, weeklyCreditCap: 500, creditsThisWeek: 120 })).toEqual([
      "Google searches left today: 41 of 80",
      "Firecrawl credits left this week: 380 of 500",
    ]);
  });
  it("says the lookups' reserve after Google's searches (23 Nov)", () => {
    expect(
      allowanceParts({ googleSearchesLeftToday: 180, googleSearchesPerDay: 200, lookupsLeftToday: 50, lookupsPerDay: 50, weeklyCreditCap: 500, creditsThisWeek: 0 }),
    ).toEqual(["Google searches left today: 180 of 200", "lookups left: 50 of 50", "Firecrawl credits left this week: 500 of 500"]);
    expect(allowanceParts({ googleSearchesLeftToday: 0, googleSearchesPerDay: 200, lookupsLeftToday: -2, lookupsPerDay: 50 })).toEqual([
      "Google searches left today: 0 of 200",
      "lookups left: 0 of 50",
    ]);
    expect(allowanceParts({ lookupsLeftToday: 5, lookupsPerDay: 50 })).toEqual([]);
  });
  it("leaves out a limit it isn't told, and never shows a negative", () => {
    expect(allowanceParts({})).toEqual([]);
    expect(allowanceParts({ googleSearchesLeftToday: 3, googleSearchesPerDay: null })).toEqual([]);
    expect(allowanceParts({ weeklyCreditCap: 100, creditsThisWeek: 130 })).toEqual(["Firecrawl credits left this week: 0 of 100"]);
    expect(allowanceParts({ weeklyCreditCap: 100 })).toEqual(["Firecrawl credits left this week: 100 of 100"]);
  });
});

describe("employerLine (22 Nov)", () => {
  it("never shows the board that posted a job as its employer", () => {
    expect(employerLine({ company: "eFinancialCareers", employerNamed: false })).toBe("Employer not named (via eFinancialCareers)");
  });
  it("shows an agency's repost under the employer it names, with the agency beside it", () => {
    expect(employerLine({ company: "Citi", postedBy: "eFinancialCareers", employerNamed: true })).toBe("Citi (via eFinancialCareers)");
    expect(employerLine({ company: "Citi" })).toBe("Citi");
  });
});

describe("inNewView (SRCH-25, 22 Nov)", () => {
  it("keeps a job in the New view after it is opened here, until the server says it was seen", () => {
    const found = { foundBy: { channel: "board_search" as const, at: "2026-11-22T10:00:00Z" } };
    expect(inNewView({ ...found, seenAt: undefined })).toBe(true);
    expect(inNewView({ ...found, seenAt: "2026-11-22T11:00:00Z" })).toBe(false);
    expect(inNewView({ foundBy: undefined, seenAt: undefined })).toBe(false);
  });
});

describe("reading previews in bulk (23 Nov)", () => {
  it("says what the read came to, only the parts that happened", () => {
    expect(previewReadMessage({ read: 10, added: 7, underBar: 2, hidden: 0, unread: 1, unscored: 0 })).toBe(
      "Read 10: 7 added to your list, 2 under your bar, 1 couldn't be read.",
    );
    expect(previewReadMessage({ read: 2, added: 0, underBar: 0, hidden: 0, unread: 0, unscored: 0 })).toBe("Read 2: nothing new.");
  });

  it("says why it stopped", () => {
    expect(previewReadMessage({ read: 1, added: 1, underBar: 0, hidden: 1, unread: 0, unscored: 0 }, [{ message: "The scoring limit is used up." }])).toBe(
      "Read 1: 1 added to your list, 1 hidden by your profile. Stopped: The scoring limit is used up.",
    );
  });

  it("sends the ticked ones still listed, in the list's order, twenty at most", () => {
    const listed = Array.from({ length: 25 }, (_, i) => ({ id: `p${i}` }));
    expect(selectedPreviews(listed, new Set(["p3", "p1", "gone"]))).toEqual(["p1", "p3"]);
    expect(selectedPreviews(listed, new Set(listed.map((j) => j.id)))).toHaveLength(20);
  });

  it("lists previews outside your places after those in them", () => {
    const jobs = [
      { id: "far", previewMatch: 0.9, outsidePlaces: true },
      { id: "near", previewMatch: 0.6 },
      { id: "nearer", previewMatch: 0.7 },
    ];
    expect(sortPreviews(jobs).map((j) => j.id)).toEqual(["nearer", "near", "far"]);
  });
});

// 4 Dec (M12): Himalayas and Arbeitnow write every country a job is open to into `location.raw`.
describe("long location lists (M12)", () => {
  const EUROPE35 = [
    "Albania", "Andorra", "Austria", "Belarus", "Belgium", "Bosnia and Herzegovina", "Bulgaria", "Croatia", "Cyprus",
    "Czechia", "Denmark", "Estonia", "Finland", "France", "Germany", "Greece", "Hungary", "Iceland", "Ireland", "Italy",
    "Latvia", "Lithuania", "Luxembourg", "Malta", "Netherlands", "Norway", "Poland", "Portugal", "Romania", "Spain",
    "Sweden", "Switzerland", "Ukraine", "United Kingdom", "Åland Islands",
  ];
  const newRocket = { location: { raw: `Remote (${EUROPE35.join(", ")})` }, remote: "remote" as const };

  it("names the region, once, for the NewRocket posting", () => {
    expect(EUROPE35).toHaveLength(35);
    expect(formatLocation(newRocket)).toBe("Remote · Europe (35 countries)");
  });

  it("leads with the person's own country when the job is open to it", () => {
    expect(formatLocation(newRocket, { home: "GB" })).toBe("Remote · United Kingdom + 34 countries");
    expect(formatLocation(newRocket, { home: "United Kingdom" })).toBe("Remote · United Kingdom + 34 countries");
    expect(formatLocation(newRocket, { home: "uk" })).toBe("Remote · United Kingdom + 34 countries");
    // Not among them: the region again.
    expect(formatLocation(newRocket, { home: "US" })).toBe("Remote · Europe (35 countries)");
  });

  it("counts countries from more than one region", () => {
    const job = { location: { raw: "Remote (United States, Canada, United Kingdom, Germany, India)" }, remote: "remote" as const };
    expect(formatLocation(job)).toBe("Remote · 5 countries");
    expect(formatLocation(job, { home: "IN" })).toBe("Remote · India + 4 countries");
  });

  it("counts places when not all are countries, and folds a bare list of countries", () => {
    expect(formatLocation({ location: { raw: "Remote (London, Paris, Berlin, Madrid)" }, remote: "remote" })).toBe("Remote · 4 places");
    expect(formatLocation({ location: { raw: "Germany, France, Spain, Italy" }, remote: null })).toBe("Europe (4 countries)");
    expect(formatLocation({ location: { raw: "Germany, France, Spain, Italy" }, remote: "hybrid" })).toBe("Hybrid · Europe (4 countries)");
  });

  it("leaves short locations as they were, and says remote once", () => {
    expect(formatLocation({ location: { raw: "London, UK", city: "London" }, remote: "hybrid" })).toBe("London, hybrid");
    expect(formatLocation({ location: { raw: "London, Greater London, England, United Kingdom" }, remote: null })).toBe(
      "London, Greater London, England, United Kingdom",
    );
    expect(formatLocation({ location: { raw: "Manchester" }, remote: "onsite" })).toBe("Manchester");
    expect(formatLocation({ location: { raw: "Remote (United Kingdom, Netherlands)" }, remote: "remote" })).toBe(
      "Remote · United Kingdom, Netherlands",
    );
    expect(formatLocation({ location: { raw: "Remote (worldwide)" }, remote: "remote" })).toBe("Remote · worldwide");
  });

  it("keeps the whole list for the tooltip, and nothing for a short one", () => {
    expect(locationTitle(newRocket)).toBe(EUROPE35.join(", "));
    expect(locationTitle({ location: { raw: "London, UK", city: "London" } })).toBeUndefined();
    expect(locationTitle({ location: { raw: "Remote (United Kingdom, Netherlands)" } })).toBeUndefined();
  });

  it("folds a run of more than ten countries in an ad, keeping the words either side", () => {
    const ad = `Intro line.\nWe hire in ${EUROPE35.join(", ")}. Apply soon.\nBenefits: pension, gym, laptop.`;
    expect(foldCountryLists(ad)).toBe("Intro line.\nWe hire in Albania, Andorra, Austria … and 32 more countries. Apply soon.\nBenefits: pension, gym, laptop.");
    const listed = `Open to: ${EUROPE35.slice(0, 11).join(", ")} and Spain only`;
    expect(foldCountryLists(listed)).toBe("Open to: Albania, Andorra, Austria … and 9 more countries only");
  });

  it("leaves ten countries or fewer, and ordinary comma lists, alone", () => {
    const ten = `Open in ${EUROPE35.slice(0, 10).join(", ")}.`;
    expect(foldCountryLists(ten)).toBe(ten);
    const skills = "Python, SQL, Excel, Tableau, Power BI, R, Git, Docker, AWS, Azure, Spark, Airflow";
    expect(foldCountryLists(skills)).toBe(skills);
  });
});

describe("roleDates (6 Dec: a year alone)", () => {
  it("prints years, a year-only date the same as a month, and never a month", () => {
    expect(roleDates({ start: "2025", end: "present" })).toBe("2025 – present");
    expect(roleDates({ start: "2025-02", end: "2025-02" })).toBe("2025");
    expect(roleDates({ start: "2025", end: "2025" })).toBe("2025");
    expect(roleDates({ start: "2022", end: "2026" })).toBe("2022 – 2026");
    expect(roleDates({ start: "2024-08", end: "2025" })).toBe("2024 – 2025");
  });

  it("prints nothing for an undated project, and one date when only one is given", () => {
    expect(roleDates({ start: "", end: "" })).toBe("");
    expect(roleDates({ start: "", end: "present" })).toBe("");
    expect(roleDates({ start: "2024", end: "" })).toBe("2024");
  });
});
