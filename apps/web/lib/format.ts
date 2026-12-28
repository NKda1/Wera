import { regionName } from "./regions";
import type { Ats, Channel, Job, Role, ScoredJob } from "./types";

const DAY_MS = 24 * 60 * 60 * 1000;

const CURRENCY: Record<string, string> = { GBP: "£", EUR: "€", USD: "$", CHF: "CHF " };

export function formatSalary(salary: Job["salary"]): string {
  if (!salary || (salary.min == null && salary.max == null)) return "salary not listed";
  const sym = CURRENCY[salary.currency] ?? `${salary.currency} `;
  const k = (n: number) => `${Math.round(n / 1000)}k`;
  if (salary.min != null && salary.max != null) return `${sym}${Math.round(salary.min / 1000)}–${k(salary.max)}`;
  return `${sym}${k((salary.min ?? salary.max)!)}`;
}

export function formatAge(iso: string | undefined, now: Date = new Date()): string {
  if (!iso) return "date unknown";
  const days = Math.round((now.getTime() - new Date(iso).getTime()) / DAY_MS);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 7) return `${days} days ago`;
  const weeks = Math.round(days / 7);
  return weeks === 1 ? "1 week ago" : `${weeks} weeks ago`;
}

/**
 * The age, hedged when the date was a hedge.
 *
 * Only an employer's own ATS feed gives a real timestamp. A board or an alert email says
 * "3 days ago", which `normalise.parse_posted` turns into an ISO string indistinguishable
 * from a real one — so the hedge has to be carried through from `postedPrecision` or the
 * screen quietly overstates what WERA knows.
 */
export function formatPostedAge(job: Pick<Job, "postedAt" | "postedPrecision">, now: Date = new Date()): string {
  // SRCH-24: an undated posting is kept, and says so in the person's words rather than WERA's.
  // 20 Dec (beta): always said as the posting date. A bare "about 2 weeks ago" sat beside "Search 19 Dec ·
  // 15 hours ago" and read as when the job was searched.
  if (!job.postedAt) return "posting date not given";
  const age = formatAge(job.postedAt, now);
  if (job.postedPrecision !== "approximate") return age === "today" ? "posted today" : `posted ${age}`;
  return age === "today" || age === "yesterday" ? `posted ${age} (approx.)` : `posted about ${age}`;
}

/**
 * MATCH-10: what WERA knows about whether this posting is still open.
 *
 * Returns empty for `open` — a confirmed job needs no annotation, and labelling every live job
 * would make the one unconfirmed job invisible. `unverified` is deliberately distinct from
 * `unreachable`: WERA never asked versus WERA asked and couldn't tell, and claiming to have
 * checked a job it never looked at would be a small lie told on every card.
 */
export function formatLiveness(
  job: Pick<ScoredJob, "liveness" | "lastConfirmedAt" | "closedAt"> & Partial<Pick<ScoredJob, "possiblyClosed">>,
  now: Date = new Date(),
): string {
  // LIFE-03: on the "Possibly closed" list, say why it is there before anything else.
  if (job.possiblyClosed && job.liveness !== "gone") return "not confirmed open in over a week";
  if (job.liveness === "gone") {
    const when = formatAge(job.closedAt, now);
    return when === "date unknown" ? "no longer listed" : `no longer listed · closed ${when}`;
  }
  if (job.liveness === "unreachable") {
    const when = formatAge(job.lastConfirmedAt, now);
    return when === "date unknown" ? "couldn't confirm this is still open" : `last confirmed open ${when}`;
  }
  return "";
}

/** SRCH-25: new from the moment a run adds it until the person opens it or decides on it. Jobs
 *  saved before tagging existed have no `foundBy`, and none of them is new to anyone. */
export function isNew(job: Pick<Job, "foundBy" | "seenAt">): boolean {
  return Boolean(job.foundBy) && !job.seenAt;
}

/** SRCH-25, 22 Nov: whether a job belongs in the Jobs screen's New view. The server's answer, not
 *  this session's opens: a card opened here loses its "New" tag at once but stays in the view until
 *  the next load, so opening it never makes it vanish. */
export const inNewView = (job: Pick<Job, "foundBy" | "seenAt">): boolean => isNew(job);

const ORIGIN: Record<Channel, string> = {
  board_search: "Search",
  email_alert: "Email",
  watchlist: "Employer feed",
  manual: "Added",
};

/** SRCH-31/32: the job APIs, as a job's origin names them ("Search 12 Nov, 08:54 · via Reed"). */
export const VIA: Record<string, string> = {
  reed: "Reed",
  usajobs: "USAJOBS",
  adzuna: "Adzuna",
  careerjet: "Careerjet",
  reliefweb: "ReliefWeb",
  himalayas: "Himalayas",
  // 22 Nov: Arbeitnow (full text), Jooble (snippets behind a link never fetched).
  arbeitnow: "Arbeitnow",
  jooble: "Jooble",
};

/** The label a job API's terms ask for on every job it found, linked: Adzuna's to its home page
 *  (SRCH-32), Himalayas' to the job's own page there, or its home page without one (22 Nov). The
 *  job's Apply is untouched by this — for Himalayas it is the `applicationLink`, as their terms
 *  require. Null for a job no such API found. */
export function attribution(job: Pick<Job, "via" | "viaUrl">): { label: string; href: string } | null {
  if (job.via === "adzuna") return { label: "Jobs by Adzuna", href: "https://www.adzuna.co.uk" };
  if (job.via === "himalayas") return { label: "Jobs by Himalayas", href: job.viaUrl || "https://himalayas.app" };
  return null;
}

/** Which run found a job, to the minute: "Search 17 Nov, 08:54". The minute, not just the day,
 *  because two searches on one day are two different searches (17 Nov). */
export function foundLabel(found: NonNullable<Job["foundBy"]>): string {
  return `${ORIGIN[found.channel] ?? "Found"} ${formatDate(found.at)}, ${formatTime(found.at)}`;
}

/** Where a job came from and when: "Search 17 Nov, 08:54 · via Reed". Empty for a job saved
 *  before tagging. */
export function formatOrigin(job: Pick<Job, "foundBy" | "via">): string {
  if (!job.foundBy) return "";
  const via = job.via ? ` · via ${VIA[job.via] ?? job.via}` : "";
  return `${foundLabel(job.foundBy)}${via}`;
}

/** The urgency groups, in the order the Jobs screen shows them. Mirrors `domain.scoring.URGENCY`. */
export const URGENCY_GROUPS = [
  { id: "today", label: "Today and yesterday", hint: "Apply to these first — a graduate posting can close inside a week." },
  { id: "this_week", label: "This week", hint: "Posted in the last 7 days." },
  { id: "two_weeks", label: "Last two weeks", hint: "Still open, but the pile of applicants is deeper." },
  { id: "older", label: "Over two weeks old", hint: "Worth checking the posting is still live before you spend time on it." },
  // Deliberately its own group rather than folded into "older": filing a job under "over two
  // weeks old" claims WERA knows when it was posted, and for these it doesn't.
  { id: "unknown", label: "No date given", hint: "The source didn't say when this was posted, so it could be either." },
] as const;

export function formatAgo(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return "never";
  const mins = Math.round((now.getTime() - new Date(iso).getTime()) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} minute${mins === 1 ? "" : "s"} ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours} hour${hours === 1 ? "" : "s"} ago`;
  return formatAge(iso, now);
}

export function formatDate(iso: string | undefined, opts: Intl.DateTimeFormatOptions = { day: "numeric", month: "short" }): string {
  if (!iso) return "";
  return new Intl.DateTimeFormat("en-GB", opts).format(new Date(iso));
}

export function formatTime(iso: string | undefined): string {
  if (!iso) return "";
  return new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" }).format(new Date(iso));
}

export const year = (ym?: string) => ym?.slice(0, 4) ?? "";

/** TAIL-02: role dates come from the master CV, never from model output. Shared by the review paper and the exports.
 *  Years only, so a year-only date ("2025", 6 Dec) reads the same as a month: "2025 – present". An undated
 *  project prints nothing, and a role with only one of its dates prints that one, never " – present". */
export function roleDates(role: Pick<Role, "start" | "end">): string {
  const start = year(role.start);
  const end = role.end === "present" ? "present" : year(role.end);
  if (!start) return end === "present" ? "" : end;
  if (!end) return start;
  return start === end ? end : `${start} – ${end}`;
}

// 4 Dec (M12): every country by its region, as the agent's `places` groups them (GeoNames
// continents; the Americas split at the US–Mexico border; the Gulf and the Levant their own group;
// Turkey and Cyprus in Europe). Only what a location label needs: the code, a name and the region.
// `lib/regions.ts` names the regions and the countries boards cover; it has no membership table.
const REGION_COUNTRIES: Record<string, string> = {
  europe:
    "AD Andorra|AL Albania|AT Austria|AX Aland Islands|BA Bosnia and Herzegovina|BE Belgium|BG Bulgaria|BY Belarus|CH Switzerland|CY Cyprus|CZ Czechia|DE Germany|DK Denmark|EE Estonia|ES Spain|FI Finland|FO Faroe Islands|FR France|GB United Kingdom|GG Guernsey|GI Gibraltar|GR Greece|HR Croatia|HU Hungary|IE Ireland|IM Isle of Man|IS Iceland|IT Italy|JE Jersey|LI Liechtenstein|LT Lithuania|LU Luxembourg|LV Latvia|MC Monaco|MD Moldova|ME Montenegro|MK North Macedonia|MT Malta|NL Netherlands|NO Norway|PL Poland|PT Portugal|RO Romania|RS Serbia|RU Russia|SE Sweden|SI Slovenia|SJ Svalbard and Jan Mayen|SK Slovakia|SM San Marino|TR Turkey|UA Ukraine|VA Vatican|XK Kosovo",
  middle_east:
    "AE United Arab Emirates|BH Bahrain|IL Israel|IQ Iraq|IR Iran|JO Jordan|KW Kuwait|LB Lebanon|OM Oman|PS Palestine|QA Qatar|SA Saudi Arabia|SY Syria|YE Yemen",
  apac: "AF Afghanistan|AM Armenia|AS American Samoa|AU Australia|AZ Azerbaijan|BD Bangladesh|BN Brunei|BT Bhutan|CC Cocos Islands|CK Cook Islands|CN China|CX Christmas Island|FJ Fiji|FM Micronesia|GE Georgia|GU Guam|HK Hong Kong|ID Indonesia|IN India|IO British Indian Ocean Territory|JP Japan|KG Kyrgyzstan|KH Cambodia|KI Kiribati|KP North Korea|KR South Korea|KZ Kazakhstan|LA Laos|LK Sri Lanka|MH Marshall Islands|MM Myanmar|MN Mongolia|MO Macao|MP Northern Mariana Islands|MV Maldives|MY Malaysia|NC New Caledonia|NF Norfolk Island|NP Nepal|NR Nauru|NU Niue|NZ New Zealand|PF French Polynesia|PG Papua New Guinea|PH Philippines|PK Pakistan|PN Pitcairn|PW Palau|SB Solomon Islands|SG Singapore|TH Thailand|TJ Tajikistan|TK Tokelau|TL Timor Leste|TM Turkmenistan|TO Tonga|TV Tuvalu|TW Taiwan|UZ Uzbekistan|VN Vietnam|VU Vanuatu|WF Wallis and Futuna|WS Samoa",
  latin_america:
    "AG Antigua and Barbuda|AI Anguilla|AR Argentina|AW Aruba|BB Barbados|BL Saint Barthelemy|BO Bolivia|BQ Caribbean Netherlands|BR Brazil|BS Bahamas|BZ Belize|CL Chile|CO Colombia|CR Costa Rica|CU Cuba|CW Curacao|DM Dominica|DO Dominican Republic|EC Ecuador|FK Falkland Islands|GD Grenada|GF French Guiana|GP Guadeloupe|GT Guatemala|GY Guyana|HN Honduras|HT Haiti|JM Jamaica|KN Saint Kitts and Nevis|KY Cayman Islands|LC Saint Lucia|MF Saint Martin|MQ Martinique|MS Montserrat|MX Mexico|NI Nicaragua|PA Panama|PE Peru|PR Puerto Rico|PY Paraguay|SR Suriname|SV El Salvador|SX Sint Maarten|TC Turks and Caicos Islands|TT Trinidad and Tobago|UY Uruguay|VC Saint Vincent and the Grenadines|VE Venezuela|VG British Virgin Islands|VI U.S. Virgin Islands",
  africa:
    "AO Angola|BF Burkina Faso|BI Burundi|BJ Benin|BW Botswana|CD Democratic Republic of the Congo|CF Central African Republic|CG Republic of the Congo|CI Ivory Coast|CM Cameroon|CV Cabo Verde|DJ Djibouti|DZ Algeria|EG Egypt|EH Western Sahara|ER Eritrea|ET Ethiopia|GA Gabon|GH Ghana|GM Gambia|GN Guinea|GQ Equatorial Guinea|GW Guinea-Bissau|KE Kenya|KM Comoros|LR Liberia|LS Lesotho|LY Libya|MA Morocco|MG Madagascar|ML Mali|MR Mauritania|MU Mauritius|MW Malawi|MZ Mozambique|NA Namibia|NE Niger|NG Nigeria|RE Reunion|RW Rwanda|SC Seychelles|SD Sudan|SH Saint Helena|SL Sierra Leone|SN Senegal|SO Somalia|SS South Sudan|ST Sao Tome and Principe|SZ Eswatini|TD Chad|TG Togo|TN Tunisia|TZ Tanzania|UG Uganda|YT Mayotte|ZA South Africa|ZM Zambia|ZW Zimbabwe",
  north_america: "BM Bermuda|CA Canada|GL Greenland|PM Saint Pierre and Miquelon|US United States",
};

// The other ways a posting writes a country (the agent's `places.ALIASES`, plus a few feeds use).
const COUNTRY_ALIASES: Record<string, string[]> = {
  GB: ["uk", "u.k.", "england", "scotland", "wales", "northern ireland", "britain", "great britain"],
  IE: ["republic of ireland", "eire"],
  NL: ["the netherlands", "holland"],
  CZ: ["czech republic"],
  US: ["usa", "u.s.", "u.s.a.", "us", "united states of america"],
  AE: ["uae", "u.a.e.", "emirates"],
  KR: ["korea", "republic of korea"],
  RU: ["russian federation"],
  TR: ["turkiye"],
  MD: ["republic of moldova"],
  MK: ["macedonia"],
  VA: ["vatican city", "holy see"],
  BA: ["bosnia & herzegovina"],
  CI: ["cote d'ivoire"],
  CD: ["dr congo", "drc"],
  PS: ["palestinian territory", "palestinian territories"],
  TL: ["timor-leste", "east timor"],
  CV: ["cape verde"],
  SZ: ["swaziland"],
  MM: ["burma"],
  VN: ["viet nam"],
  MO: ["macau"],
};

/** Lower case without accents, single-spaced, as the agent's `places.fold`: "Åland Islands" and
 *  "aland islands" are one name. */
function foldName(text: string): string {
  return text.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase().split(/\s+/).filter(Boolean).join(" ");
}

type CountryInfo = { code: string; region: string };

const COUNTRIES: Map<string, CountryInfo> = (() => {
  const out = new Map<string, CountryInfo>();
  for (const [region, list] of Object.entries(REGION_COUNTRIES)) {
    for (const entry of list.split("|")) {
      const code = entry.slice(0, 2);
      out.set(foldName(entry.slice(3)), { code, region });
      for (const alias of COUNTRY_ALIASES[code] ?? []) out.set(alias, { code, region });
    }
  }
  return out;
})();

const CODE_REGION = new Map([...COUNTRIES.values()].map((c) => [c.code, c.region]));

function countryOf(place: string): CountryInfo | undefined {
  return COUNTRIES.get(foldName(place).replace(/^the /, "")) ?? COUNTRIES.get(foldName(place));
}

/** A person's country as a code: "GB", "gb" and "United Kingdom" are all GB. */
function homeCode(home: string | null | undefined): string | undefined {
  const h = (home ?? "").trim();
  if (!h) return undefined;
  if (/^[a-z]{2}$/i.test(h) && CODE_REGION.has(h.toUpperCase())) return h.toUpperCase();
  return countryOf(h)?.code;
}

/** 4 Dec (M12): the places a location lists, when it lists too many to read. Himalayas and
 *  Arbeitnow write "Remote (Albania, Andorra, … Åland Islands)" — every country a job is open to —
 *  and `raw` stays as the feed wrote it (it is part of the score cache's hash). Null for a
 *  location short enough to show as it is. */
function placeList(raw: string): { places: string[]; wrapped: boolean } | null {
  const wrapped = /^\s*remote\s*\((.*)\)\s*$/is.exec(raw);
  const inner = wrapped ? wrapped[1] : raw;
  const places = inner
    .split(",")
    .map((p) => p.trim())
    .filter(Boolean);
  if (wrapped) return { places, wrapped: true };
  if (places.length <= 3) return null;
  // A bare list folds only when it reads as countries (or is very long): "London, Greater London,
  // England, United Kingdom" is one place written out, not four.
  const countries = places.filter((p) => countryOf(p)).length;
  return countries * 2 > places.length || places.length > 6 ? { places, wrapped: false } : null;
}

/** 4 Dec (M12): the short form of a long list of places. The person's own country first when it
 *  is among them ("United Kingdom + 34 countries"), else their region when every one is in it
 *  ("Europe (35 countries)"), else a count ("35 countries", or "12 places" when not all are
 *  countries). */
function shortPlaces(places: string[], home?: string): string {
  const known = places.map(countryOf);
  const allCountries = known.every(Boolean);
  const noun = (n: number) => (allCountries ? plural(n, "country", "countries") : plural(n, "place"));
  const code = homeCode(home);
  const mine = code ? places.findIndex((_, i) => known[i]?.code === code) : -1;
  if (mine >= 0) return `${places[mine]} + ${noun(places.length - 1)}`;
  const regions = new Set(known.map((k) => k?.region));
  if (allCountries && regions.size === 1) return `${regionName([...regions][0]!)} (${noun(places.length)})`;
  return noun(places.length);
}

/** Where a job is: "London, hybrid", "Remote · United Kingdom", "Remote · Europe (35 countries)".
 *  4 Dec (M12): a long list of countries is shortened (`shortPlaces`, with `home` the person's
 *  country as a code or name), and a "Remote (…)" location no longer repeats ", remote". */
export function formatLocation(job: Pick<Job, "location" | "remote">, opts: { home?: string | null } = {}): string {
  const mode = job.remote && job.remote !== "onsite" ? job.remote : null;
  const list = job.location.city ? null : placeList(job.location.raw);
  if (!list) {
    const place = job.location.city ?? job.location.raw;
    return mode ? `${place}, ${mode}` : place;
  }
  const where = list.places.length > 3 ? shortPlaces(list.places, opts.home ?? undefined) : list.places.join(", ");
  // "Remote (…)" says remote itself, whatever `remote` holds; a bare list takes the job's mode.
  const label = list.wrapped ? "Remote" : mode ? mode[0]!.toUpperCase() + mode.slice(1) : "";
  if (!where) return label || job.location.raw;
  return label ? `${label} · ${where}` : where;
}

/** 4 Dec (M12): the whole list behind a shortened location, for the label's `title` tooltip.
 *  Undefined when `formatLocation` showed the location as it is. */
export function locationTitle(job: Pick<Job, "location">): string | undefined {
  if (job.location.city) return undefined;
  const list = placeList(job.location.raw);
  return list && list.places.length > 3 ? list.places.join(", ") : undefined;
}

// Any country name or alias, longest first, for finding one at the edge of a sentence.
const COUNTRY_PATTERN = [...COUNTRIES.keys()]
  .sort((a, b) => b.length - a.length)
  .map((n) => n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"))
  .join("|");
const ENDS_IN_COUNTRY = new RegExp(`^(.*?)(?<![\\p{L}])(${COUNTRY_PATTERN})\\s*$`, "iu");
const STARTS_WITH_COUNTRY = new RegExp(`^(\\s*)(${COUNTRY_PATTERN})(?![\\p{L}])(.*)$`, "isu");
const TWO_COUNTRIES = new RegExp(`^(\\s*)(${COUNTRY_PATTERN})(\\s+(?:and|or|&)\\s+)(${COUNTRY_PATTERN})(?![\\p{L}])(.*)$`, "isu");

/** A list item that is one country exactly, less an Oxford comma's "and"/"or". */
function exactCountry(part: string): string | null {
  const bare = part.trim().replace(/^(?:and|or|&)\s+/i, "").replace(/[.;:]$/, "").trim();
  return bare && countryOf(bare) ? bare : null;
}

/** The text with its accents dropped letter by letter, so the country patterns (written without
 *  accents) find "Åland Islands" and a match's offsets still point into the original. */
function plain(s: string): string {
  return Array.from(s, (ch) => Array.from(ch.normalize("NFD"))[0] ?? ch).join("");
}

/** A run's first item: the words before it, and the country it ends in ("… in Albania"). */
function leadOf(part: string): { before: string; name: string } | null {
  const m = ENDS_IN_COUNTRY.exec(plain(part));
  if (!m) return null;
  const at = m[1]!.length;
  return { before: part.slice(0, at), name: part.slice(at).trim() };
}

/** A run's last item, when it carries the rest of the sentence: "Sweden and Switzerland only." or
 *  "Åland Islands." — the countries in it and the words after them. */
function tailOf(part: string): { names: string[]; after: string } | null {
  const text = plain(part);
  const two = TWO_COUNTRIES.exec(text);
  if (two) {
    const a = two[1]!.length;
    const b = a + two[2]!.length + two[3]!.length;
    return { names: [part.slice(a, a + two[2]!.length), part.slice(b, b + two[4]!.length)], after: part.slice(b + two[4]!.length) };
  }
  const one = STARTS_WITH_COUNTRY.exec(text);
  if (one && /^\s*(?:[.;:)!?]|$|\s+(?:only|and|or)\b)/i.test(one[3]!)) {
    const a = one[1]!.length;
    return { names: [part.slice(a, a + one[2]!.length)], after: part.slice(a + one[2]!.length) };
  }
  return null;
}

/** 4 Dec (M12): a job ad's run of more than ten countries ("open to candidates in Albania,
 *  Andorra, Austria, …"), folded to "Albania, Andorra, Austria … and 32 more countries". The words
 *  either side of the run stay. Line by line, so a list never runs across paragraphs. Names are
 *  matched as the agent's `places` writes them, accents ignored ("Åland Islands"). */
export function foldCountryLists(text: string, { over = 10, keep = 3 }: { over?: number; keep?: number } = {}): string {
  return text
    .split("\n")
    .map((line) => {
      if ((line.match(/,/g) ?? []).length < over - 1) return line;
      const parts = line.split(",");
      const out: string[] = [];
      let i = 0;
      while (i < parts.length) {
        // A run starts where a part ends in a country ("… in Albania") and the next is one.
        const lead = i + 1 < parts.length && exactCountry(parts[i + 1]!) ? leadOf(parts[i]!) : null;
        if (!lead) {
          out.push(parts[i]!);
          i += 1;
          continue;
        }
        const names = [lead.name];
        let j = i + 1;
        while (j < parts.length && exactCountry(parts[j]!)) {
          names.push(exactCountry(parts[j]!)!);
          j += 1;
        }
        const tail = j < parts.length ? tailOf(parts[j]!) : null;
        if (tail) {
          names.push(...tail.names);
          j += 1;
        }
        if (names.length <= over) out.push(...parts.slice(i, j));
        else out.push(`${lead.before}${names.slice(0, keep).join(", ")} … and ${names.length - keep} more countries${tail?.after ?? ""}`);
        i = j;
      }
      return out.join(",");
    })
    .join("\n");
}

const SITE_NAMES: Record<string, string> = {
  "brightnetwork.co.uk": "Bright Network",
  "gradcracker.com": "Gradcracker",
  "welcometothejungle.com": "Welcome to the Jungle",
  "builtinlondon.uk": "Built In London",
};

const ALERT_NAMES: Record<string, string> = {
  "linkedin-alert": "LinkedIn alert",
  "indeed-alert": "Indeed alert",
  "brightnetwork-alert": "Bright Network alert",
  "gradcracker-alert": "Gradcracker alert",
};

// The employer job systems a job can carry. The last four are international organisations' (SRCH-34).
export const VENDOR_NAMES: Record<Ats["vendor"], string> = {
  greenhouse: "Greenhouse",
  lever: "Lever",
  ashby: "Ashby",
  recruitee: "Recruitee",
  personio: "Personio",
  workable: "Workable",
  smartrecruiters: "SmartRecruiters",
  teamtailor: "Teamtailor",
  bamboohr: "BambooHR",
  // 8 Dec (M33): employers' own boards on three more systems.
  pinpoint: "Pinpoint",
  gem: "Gem",
  polymer: "Polymer",
  un_careers: "UN Careers",
  taleo: "Taleo",
  workday: "Workday",
  successfactors: "SuccessFactors",
};

export function siteName(domain: string): string {
  return SITE_NAMES[domain] ?? domain;
}

export function sourceName(channel: Channel, detail: string): string {
  switch (channel) {
    case "board_search":
      return `${siteName(detail)} search`;
    case "email_alert":
      return ALERT_NAMES[detail] ?? "Alert email";
    case "watchlist":
      return "Watchlist";
    case "manual":
      return "Pasted by you";
  }
}

/** "LinkedIn alert → full post on Greenhouse", "Bright Network search + Indeed alert · Lever", … */
export function sourceLine(job: Pick<Job, "sources" | "ats" | "descriptionStatus">): string {
  const names = [...new Set(job.sources.map((s) => sourceName(s.channel, s.detail)))];
  const joined = names.join(" + ");
  if (job.descriptionStatus === "missing") return `${joined} only · no public posting found`;
  if (!job.ats) return joined;
  const vendor = VENDOR_NAMES[job.ats.vendor];
  const onlyAlerts = job.sources.every((s) => s.channel === "email_alert");
  return onlyAlerts ? `${joined} → full post on ${vendor}` : `${joined} · ${vendor}`;
}

export function pct(n: number): string {
  return `${Math.round(n * 100)}%`;
}

export function slug(s: string): string {
  return s
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "");
}

export function plural(n: number, word: string, pluralWord = `${word}s`): string {
  return `${n} ${n === 1 ? word : pluralWord}`;
}

/** A skill's place on the Upskills page, so a pack's "Missing" list links straight to it (UPSK-04). */
export function upskillAnchor(term: string): string {
  return `skill-${term.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "")}`;
}

/** LIFE-02: when applications close, when a source said. Empty without a date, or once it has passed
 *  (the job is closed by then). */
export function formatClosing(job: Pick<ScoredJob, "closesAt">, now: Date = new Date()): string {
  if (!job.closesAt) return "";
  const days = Math.round((Date.parse(`${job.closesAt.slice(0, 10)}T23:59:59`) - now.getTime()) / 86_400_000);
  if (days < 0) return "";
  if (days === 0) return "closes today";
  if (days === 1) return "closes tomorrow";
  return days <= 14 ? `closes in ${days} days` : `closes ${formatDate(job.closesAt)}`;
}

/** SRCH-34: an international organisation's grade, and who the post is open to. */
export function formatInternational(job: Pick<ScoredJob, "international">): string {
  const post = job.international;
  if (!post) return "";
  const who = post.recruitment === "international" ? "internationally recruited" : post.recruitment === "local" ? "locally recruited" : "";
  return [post.grade, who].filter(Boolean).join(" · ");
}

/** LIFE-04: open two months or more — often a standing advert rather than a vacancy. */
export function formatEvergreen(job: Pick<ScoredJob, "evergreen">): string {
  return job.evergreen ? "open 60+ days — may be a standing advert" : "";
}

const SMALL_WORDS = new Set(["of", "and", "the", "for", "de", "du", "la", "le", "von", "van", "der", "da", "di", "y", "&"]);

/** A name written all in capitals, in ordinary case (20 Nov): "ELEANOR VANCE" → "Eleanor Vance".
 *  The agent's `text.display_case`, so a sign-off reads the same on the page and in the PDF. Only
 *  text that is *all* capitals changes; capital words of two letters, or with no vowel, are
 *  acronyms and stay. With `brand`, a single capitalised word stays too ("AECOM", "KPMG"). */
export function displayCase(s: string, { brand = false }: { brand?: boolean } = {}): string {
  const text = s.split(/\s+/).filter(Boolean).join(" ");
  if (!/\p{L}/u.test(text) || text !== text.toUpperCase()) return text;
  const words = text.split(" ");
  if (brand && words.length === 1) return text;
  return words
    .map((word, i) => {
      const bare = word.replace(/[^A-Za-z]/g, "");
      if (i > 0 && SMALL_WORDS.has(word.toLowerCase())) return word.toLowerCase();
      if (words.length > 1 && bare && (bare.length <= 2 || (bare.length <= 5 && !/[AEIOU]/.test(bare)))) return word;
      return word
        .toLowerCase()
        .replace(/(^|[^\p{L}])(\p{L})/gu, (_m, pre: string, ch: string) => pre + ch.toUpperCase())
        .replace(/(?<=['’])S\b/g, "s");
    })
    .join(" ");
}

/** 21 Nov: a preview's label, from its CV match (`previewMatch`) and the agent's cut-offs. Never
 *  the number: the match is a similarity, not a fit, and "0.81" beside a fit of 8.1 would read as
 *  one scale. Without cut-offs (an older agent) these are the agent's own defaults. */
export type PreviewLabel = { id: "strong" | "good" | "possible"; label: string };

export const PREVIEW_CUTOFFS = { strong: 0.8, good: 0.72 } as const;

export function previewLabel(match: number | null | undefined, cutoffs: { strong: number; good: number } = PREVIEW_CUTOFFS): PreviewLabel {
  if (match != null && match >= cutoffs.strong) return { id: "strong", label: "Strong match" };
  if (match != null && match >= cutoffs.good) return { id: "good", label: "Good match" };
  return { id: "possible", label: "Possible match" };
}

/** A preview's employer line: the employer, and the job API that found it ("via Adzuna"). An
 *  agency's repost names the agency too, as a scored card does. A link the hunter found (22 Nov,
 *  `foundOn`) names the site it was found on, and only an employer something named: "Found on
 *  Totaljobs" when nothing did, never the board as if it were hiring. */
export function previewSource(job: Pick<Job, "company" | "postedBy" | "via" | "foundOn"> & { employerNamed?: boolean }): string {
  if (job.foundOn) {
    const site = job.foundOn.site;
    return job.foundOn.employerKnown && job.employerNamed !== false ? `${employerLine(job, "posted by")} · found on ${site}` : `Found on ${site}`;
  }
  const via = job.via ? ` · via ${VIA[job.via] ?? job.via}` : "";
  return `${employerLine(job, "posted by")}${via}`;
}

/** Previews best match first, then newest posted — the order the agent sends, kept after a local
 *  change (one read or dismissed) so the list never reshuffles under the pointer. 23 Nov: those
 *  outside the person's places after every one in them, as "Read the best N" takes them. */
export function sortPreviews<T extends Pick<Job, "previewMatch" | "postedAt"> & { outsidePlaces?: boolean }>(jobs: T[]): T[] {
  return [...jobs].sort(
    (a, b) =>
      Number(Boolean(a.outsidePlaces)) - Number(Boolean(b.outsidePlaces)) ||
      (b.previewMatch ?? -1) - (a.previewMatch ?? -1) ||
      (b.postedAt ?? "").localeCompare(a.postedAt ?? ""),
  );
}

/** 23 Nov: how many "Read the best N" can offer — 5, 10, 20 — and the ones it reads: the first N the
 *  section lists, as the agent picks them (`best`). */
export const PREVIEW_READ_SIZES = [5, 10, 20] as const;
export const PREVIEW_READ_MAX = 20;

type PreviewTally = { read: number; added: number; underBar: number; hidden: number; unread: number; unscored: number };

/** 23 Nov: the toast a bulk preview read ends with — "Read 10: 7 added to your list, 2 under your
 *  bar, 1 couldn't be read" — the parts that happened, and why it stopped when something did. */
export function previewReadMessage(tally: PreviewTally, errors: { message: string }[] = []): string {
  const parts = [
    tally.added ? `${tally.added} added to your list` : "",
    tally.underBar ? `${tally.underBar} under your bar` : "",
    tally.hidden ? `${tally.hidden} hidden by your profile` : "",
    tally.unscored ? `${tally.unscored} not scored yet` : "",
    tally.unread ? `${tally.unread} couldn't be read` : "",
  ].filter(Boolean);
  const said = `Read ${tally.read}: ${parts.join(", ") || "nothing new"}.`;
  return errors[0] ? `${said} Stopped: ${errors[0].message}` : said;
}

/** 23 Nov: ticked previews still listed, in the list's order, at most `PREVIEW_READ_MAX` — what
 *  "Read selected (n)" sends. */
export function selectedPreviews(listed: Pick<Job, "id">[], ticked: ReadonlySet<string>): string[] {
  return listed.filter((j) => ticked.has(j.id)).map((j) => j.id).slice(0, PREVIEW_READ_MAX);
}

/** How many previews the section's heading counts: the agent's total less the ones dismissed or
 *  read here that this page's list still carries. A page refreshed since has already dropped them
 *  from `total`, so ids no longer in the list aren't taken off twice. */
export function previewsLeft(total: number, listed: Pick<Job, "id">[], gone: ReadonlySet<string>): number {
  const pending = listed.filter((j) => gone.has(j.id)).length;
  return Math.max(total - pending, listed.length - pending, 0);
}

/** H4 (21 Nov): what is left of the two allowances a search spends, as the Settings line shows
 *  them. A limit the agent doesn't report is left out rather than guessed. 23 Nov: the Serper day
 *  has a lookups' reserve past the searches' share ("Google searches left today: 180 of 200 ·
 *  lookups left: 50 of 50"). */
export function allowanceParts(s: {
  googleSearchesLeftToday?: number | null;
  googleSearchesPerDay?: number | null;
  lookupsLeftToday?: number | null;
  lookupsPerDay?: number | null;
  weeklyCreditCap?: number | null;
  creditsThisWeek?: number | null;
}): string[] {
  const parts: string[] = [];
  if (s.googleSearchesLeftToday != null && s.googleSearchesPerDay != null) {
    parts.push(`Google searches left today: ${Math.max(s.googleSearchesLeftToday, 0)} of ${s.googleSearchesPerDay}`);
    if (s.lookupsLeftToday != null && s.lookupsPerDay != null) {
      parts.push(`lookups left: ${Math.max(s.lookupsLeftToday, 0)} of ${s.lookupsPerDay}`);
    }
  }
  if (s.weeklyCreditCap != null) {
    parts.push(`Firecrawl credits left this week: ${Math.max(s.weeklyCreditCap - (s.creditsThisWeek ?? 0), 0)} of ${s.weeklyCreditCap}`);
  }
  return parts;
}

/** 22 Nov: who a job is for, as its card and review screen say it. An agency's repost reads under
 *  the employer it names, with the agency beside it ("Citi (via eFinancialCareers)", 20 Nov); a
 *  board's or agency's post that names no employer says so rather than show the board as the
 *  employer (Reed gives "eFinancialCareers" as the employer of the posts it carries for that
 *  board). The agent decides which is which (`employerNamed`). */
export function employerLine(job: { company: string; postedBy?: string | null; employerNamed?: boolean }, by: "via" | "posted by" = "via"): string {
  if (job.employerNamed === false) return `Employer not named (${by} ${job.company})`;
  return job.postedBy ? `${job.company} (${by} ${job.postedBy})` : job.company;
}
