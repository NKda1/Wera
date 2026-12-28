// Browser-side client. It only ever calls WERA's own routes (ARCHITECTURE §7.2 #11);
// provider keys and URLs never appear here.

import type {
  ApplicationStatus,
  ApplicationListItem,
  ApplicationWithJob,
  AtsCompare,
  AtsReport,
  Bullet,
  Contact,
  CvFile,
  CvFileSaved,
  CvInsights,
  CvPreview,
  CvProposal,
  CvReview,
  CvStrength,
  Estimate,
  FeedbackSaved,
  FormatCheck,
  IntakeChannel,
  IntakeRun,
  FamilySuggestion,
  JobPreferences,
  JobsCleared,
  JobTranslationOut,
  MasterCV,
  MasterCvPreview,
  MasterLetter,
  PreviewRead,
  ProfileProposalResult,
  ScoredJob,
  SavedProfile,
  SearchProfile,
  Settings,
  SettingsResponse,
  SiteOption,
  SuggestionList,
  UpskillsAiSummary,
  UpskillsAiSummaryState,
  UpskillsLine,
  UpgradeProposal,
  ImproveKeywords,
  ImproveProposal,
  UpskillsVersion,
  WritingReport,
} from "./types";
import type { ImproveIn } from "./cvImprove";
import type { UpgradeIn } from "./cvUpgrade";

/** 4 Dec (M7): `POST /upskills/summary/line`'s body (the agent's `UpskillsLineIn`; request bodies
 *  aren't generated). */
export type UpskillsLineIn = { term: string; roleId?: string };

export class ApiRequestError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public fields?: Record<string, string>,
  ) {
    super(message);
  }
}

/** SET-08 (23 Nov): a 404 that means the running agent predates the route, not that the thing asked
 *  about is missing. Two shapes: no WERA error body at all (FastAPI's own "Not Found", for a path
 *  the agent has no route for), or `NOT_FOUND` from a route whose path an older agent would have
 *  read as another route's id — `/jobs/previews/read` fell through to `/jobs/{id}/read` with the id
 *  "previews" and answered "That job doesn't exist" (live, 23 Nov). */
export const RESTART_AGENT = "The agent needs a restart for this. Restart `pnpm dev`, then try again.";
const SHADOWED_ROUTES = [/^\/api\/jobs\/previews\/read$/];

export function restartHint(path: string, status: number, code: string): string | null {
  if (status !== 404) return null;
  if (code === "HTTP_404") return RESTART_AGENT;
  if (code === "NOT_FOUND" && SHADOWED_ROUTES.some((re) => re.test(path.split("?")[0]))) return RESTART_AGENT;
  return null;
}

async function call<T>(path: string, init?: { method?: string; body?: unknown }): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      method: init?.method ?? "GET",
      headers: init?.body !== undefined ? { "content-type": "application/json" } : undefined,
      body: init?.body !== undefined ? JSON.stringify(init.body) : undefined,
      cache: "no-store",
    });
  } catch {
    throw new ApiRequestError(0, "NETWORK", "Can't reach the WERA server. Is it still running?");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const err = data?.error;
    const code = err?.code ?? "HTTP_" + res.status;
    const hint = restartHint(path, res.status, code);
    throw new ApiRequestError(res.status, hint ? "AGENT_RESTART" : code, hint ?? err?.message ?? "Something went wrong.", err?.fields);
  }
  return data as T;
}

/** A file upload. `fetch` sets the multipart boundary itself, so no content-type is set here. */
async function upload<T>(path: string, file: File): Promise<T> {
  const form = new FormData();
  form.append("file", file);
  let res: Response;
  try {
    res = await fetch(path, { method: "POST", body: form, cache: "no-store" });
  } catch {
    throw new ApiRequestError(0, "NETWORK", "Can't reach the WERA server. Is it still running?");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const err = data?.error;
    throw new ApiRequestError(res.status, err?.code ?? "HTTP_" + res.status, err?.message ?? "Couldn't read that file.", err?.fields);
  }
  return data as T;
}

export type { Estimate };
/** MATCH-11: the reject dialog's chips, as the codes WERA learns from. Free text goes in `reason`. */
export type ReasonCode = "wrong_level" | "wrong_location" | "not_my_field" | "pay_too_low" | "applied_elsewhere";
export type Decision = { action: "approve" | "snooze" | "reject" | "unhide"; days?: 1 | 3 | 7; reasonCode?: ReasonCode; reason?: string; force?: boolean };

export const api = {
  decide: (jobId: string, d: Decision) => call<ScoredJob>(`/api/jobs/${jobId}/decision`, { method: "POST", body: d }),
  /** SRCH-25: the person opened this job, so its New tag goes. */
  /** 21 Dec (page speed): one job whole — the Jobs list holds brief copies, so a card fetches its post when opened. */
  getJob: (jobId: string) => call<ScoredJob>(`/api/jobs/${encodeURIComponent(jobId)}`),
  markSeen: (jobId: string) => call<{ seen: boolean }>(`/api/jobs/${encodeURIComponent(jobId)}/seen`, { method: "POST", body: {} }),
  /** The post in a minute's reading. The first click is one fast-tier model call; the summary is kept until the post changes. */
  summariseJob: (jobId: string) => call<ScoredJob>(`/api/jobs/${encodeURIComponent(jobId)}/summary`, { method: "POST", body: {} }),
  /** 4 Dec (M13): the job's ad in `to` — one fast-tier call on the first click, then kept until the post changes. */
  translateJob: (jobId: string, to: JobTranslationOut["to"]) =>
    call<JobTranslationOut>(`/api/jobs/${encodeURIComponent(jobId)}/translate?to=${to}`, { method: "POST", body: {} }),
  markAllSeen: () => call<{ marked: number }>("/api/jobs/seen", { method: "POST", body: {} }),
  /** 21 Nov: a preview read in full — its employer's ad found and read, else its summary — and
   *  scored. Counts towards the day's scoring limit; can take a few seconds. */
  readPreview: (jobId: string) => call<PreviewRead>(`/api/jobs/${encodeURIComponent(jobId)}/read`, { method: "POST", body: {} }),
  /** 23 Nov: many previews read as one run — `best` N of what the section lists, or the `ids`
   *  ticked. Poll the run for progress; its `previews` tally says what it came to. */
  readPreviews: (body: { best: number } | { ids: string[] }) => call<{ runIds: string[] }>("/api/jobs/previews/read", { method: "POST", body }),
  /** 23 Nov (MATCH-04): the full ad for a job WERA has only a summary of. `text` pastes it, `find`
   *  looks for it once more. A job not yet approved is approved; a pack waiting for review is
   *  redrafted. `FULL_AD_NEEDED` when looking again finds nothing. */
  jobDescription: (jobId: string, body: { text: string } | { find: true }) =>
    call<ScoredJob>(`/api/jobs/${encodeURIComponent(jobId)}/description`, { method: "POST", body }),
  /** MATCH-13: a profile change the person's decisions point at — accepted, or not offered again. */
  acceptSuggestion: (id: string) => call<SearchProfile>(`/api/learning/suggestions/${encodeURIComponent(id)}/accept`, { method: "POST", body: {} }),
  dismissSuggestion: (id: string) => call<SuggestionList>(`/api/learning/suggestions/${encodeURIComponent(id)}/dismiss`, { method: "POST", body: {} }),
  /** SRCH-27: what "Clear jobs" would remove, and then removing it. A testing control. */
  clearPreview: () => call<JobsCleared>("/api/jobs/clear"),
  /** 22 Nov: what the Upskills report is built from; the page refreshes when it moves. */
  upskillsVersion: () => call<UpskillsVersion>("/api/upskills/version"),
  /** 3 Dec: the kept AI summary for the current Upskills report, or none yet, and whether it's stale. Free. */
  upskillsSummary: () => call<UpskillsAiSummaryState>("/api/upskills/summary"),
  /** 3 Dec: writes the AI summary for the current report with the model — a paid call, so the page asks once per version. */
  writeUpskillsSummary: (force = false) =>
    call<UpskillsAiSummary>(`/api/upskills/summary${force ? "?force=true" : ""}`, { method: "POST", body: {} }),
  /** 4 Dec (M7): Luna's suggested CV line for a skill the person says they have — a paid call that
   *  saves nothing. `roleId` asks for a line for that role; left out, Luna picks one. */
  upskillsLine: (term: string, roleId?: string) =>
    call<UpskillsLine>("/api/upskills/summary/line", { method: "POST", body: { term, ...(roleId ? { roleId } : {}) } satisfies UpskillsLineIn }),
  clearJobs: () => call<JobsCleared>("/api/jobs/clear", { method: "POST", body: {} }),
  importJob: (body: { url: string } | { text: string }) => call<ScoredJob>("/api/jobs/import", { method: "POST", body }),

  estimate: (channels: IntakeChannel[]) => call<Estimate>(`/api/intake/estimate?channels=${channels.join(",")}`),
  startRun: (channels: IntakeChannel[]) => call<{ runIds: string[] }>("/api/intake/run", { method: "POST", body: { channels } }),
  /** MATCH-05: score the next batch from the pool the broad search already found. */
  scoreMore: () => call<{ runIds: string[] }>("/api/intake/score-more", { method: "POST", body: {} }),
  /** CV-08 (18 Nov): re-score the board's jobs whose scores predate a CV change. */
  rescoreBoard: () => call<{ runIds: string[] }>("/api/intake/rescore?scope=board", { method: "POST", body: {} }),
  /** SRCH-13: check which postings are still open. Free — feeds, plain HTTP and a browser. */
  recheck: () => call<{ started: boolean }>("/api/jobs/recheck", { method: "POST", body: {} }),
  getRun: (id: string) => call<IntakeRun>(`/api/intake/runs/${id}`),
  cancelRun: (id: string) => call<IntakeRun>(`/api/intake/runs/${id}/cancel`, { method: "POST", body: {} }),

  /** 6 Dec (M23): the saved profile, for the profile diff opened from the CV page. */
  getProfile: () => call<SearchProfile>("/api/profile"),
  /** Saving a changed "where" re-filters the jobs already found; `refiltered` says how many moved. */
  putProfile: (p: SearchProfile) => call<SavedProfile>("/api/profile", { method: "PUT", body: p }),
  /** PRF-04: a proposal and its diff. Nothing is saved until putProfile. */
  generateProfile: () => call<ProfileProposalResult>("/api/profile/generate", { method: "POST", body: {} }),
  /** PRF-07 (1 Dec): the Job Type QA's answers, replaced whole. They lean the next generateProfile. */
  putPersona: (p: Omit<JobPreferences, "answeredAt">) => call<JobPreferences>("/api/persona", { method: "PUT", body: p }),
  // 19 Dec: the role families the saved CV points to (onboarding's "Roles you fit").
  personaSuggestions: () => call<FamilySuggestion[]>("/api/persona/suggestions"),

  /**
   * SRCH-04/12: decide about a board WERA proposed. Returns the whole list, so the screen
   * re-renders from the server's view rather than guessing at the new state.
   */
  reviewSite: (domain: string, action: "approve" | "decline") =>
    call<SiteOption[]>(`/api/sites/${encodeURIComponent(domain)}/review`, { method: "POST", body: { action } }),

  listApplications: () => call<{ items: ApplicationListItem[] }>("/api/applications"),
  getApplication: (id: string) => call<ApplicationWithJob>(`/api/applications/${id}`),
  /** Tracker updates (TRK-02/04): `submittedAt` is the day they applied (with `status: "submitted"`,
   *  or a correction); `followUpAt` and `interviewAt` clear on an explicit null. */
  patchApplication: (
    id: string,
    patch: {
      status?: ApplicationStatus;
      notes?: string;
      followUpAt?: string | null;
      submittedAt?: string;
      interviewAt?: string | null;
      reasonCode?: ReasonCode;
      reason?: string;
    },
  ) =>
    call<ApplicationWithJob>(`/api/applications/${id}`, { method: "PATCH", body: patch }),
  regenerate: (id: string, note: string) => call<ApplicationWithJob>(`/api/applications/${id}/regenerate`, { method: "POST", body: { note } }),
  approvePack: (id: string) => call<ApplicationWithJob>(`/api/applications/${id}/approve`, { method: "POST", body: {} }),
  editDocument: (docId: string, patch: { target: string; text?: string; bulletId?: string }) =>
    call<ApplicationWithJob>(`/api/documents/${docId}`, { method: "PATCH", body: patch }),
  /** What the post and the company's own About page say about it, each item quoted and checked. */
  companyBrief: (appId: string) => call<ApplicationWithJob>(`/api/applications/${appId}/company-brief`, { method: "POST", body: {} }),
  /** Redraft the letter alone, with the company brief; the pack shows as drafting until it's back. */
  rewriteLetter: (appId: string) => call<ApplicationWithJob>(`/api/applications/${appId}/letter/rewrite`, { method: "POST", body: {} }),
  /** EXP-01: the RenderCV file the CV PDF is made from, and what it prints. */
  getCvFile: (appId: string) => call<CvFile>(`/api/applications/${appId}/cv-file`),
  /** Saves the person's file, or with `reset` goes back to WERA's (keeping the design). */
  saveCvFile: (appId: string, body: { yaml: string } | { reset: true }) => call<CvFileSaved>(`/api/applications/${appId}/cv-file`, { method: "PUT", body }),
  /** The file as page images, saved or not. Problems come back as issues rather than errors. */
  previewCvFile: (appId: string, yaml: string) => call<CvPreview>(`/api/applications/${appId}/cv-file/preview`, { method: "POST", body: { yaml } }),
  // Exports are plain <a download> links to /api/documents/:id/export (EXP-01).
  /** ATSC-08: the job ad beside the CV, with each keyword's place on both. Read only. */
  getCompare: (appId: string) => call<AtsCompare>(`/api/applications/${encodeURIComponent(appId)}/compare`),
  /** 3 Dec: the pack's ATS report measured again against the current master CV, and kept. Code only, no model call. */
  recheckAts: (appId: string) => call<AtsReport>(`/api/applications/${encodeURIComponent(appId)}/ats/recheck`, { method: "POST", body: {} }),
  /** ATSC-09: verbs, numbers, summary length and skills count. Suggestions only. */
  getWriting: (appId: string) => call<WritingReport>(`/api/applications/${encodeURIComponent(appId)}/writing`),
  /** ATSC-05/06: the format lint, run on the PDF as it renders now. Works before approval. */
  getFormatChecks: (docId: string) => call<{ checks: FormatCheck[] }>(`/api/documents/${docId}/checks`),

  /** The master CV, without contact details (CV-06). */
  getCv: () => call<MasterCV>("/api/cv"),
  /** An edit by default, which never deletes anything. `replace` is a new CV from an upload or
   *  import, where `fresh` starts over instead of re-scoring the jobs (18 Nov). */
  putCv: (cv: MasterCV, opts: { replace?: boolean; fresh?: boolean } = {}) =>
    call<{ version: number; clearedJobs: number }>(
      `/api/cv${opts.replace ? `?replace=true${opts.fresh === undefined ? "" : `&fresh=${opts.fresh}`}` : ""}`,
      { method: "PUT", body: cv },
    ),
  getContact: () => call<Contact>("/api/cv/contact"),
  putContact: (c: Contact) => call<Contact>("/api/cv/contact", { method: "PUT", body: c }),
  importCv: (yaml: string) => call<MasterCV>("/api/cv/import", { method: "POST", body: { yaml } }),
  /** CV-03: a PDF, DOCX or YAML file. Returns a proposal; nothing is saved until putCv. 6 Dec: with
   *  the contact details found on it, saved only if the person keeps them (putContact). */
  uploadCv: (file: File) => upload<CvProposal>("/api/cv/upload", file),
  /** 7 Dec (M26): "Upgrade your CV" — Luna's bullets and skills from the person's paragraph, for one
   *  role or project. A paid call that saves nothing: the page stages it and "Update CV" saves. */
  upgradeCv: (body: UpgradeIn) => call<UpgradeProposal>("/api/cv/upgrade", { method: "POST", body }),
  /** 15 Dec (M49): "Improve with Luna", step one — the keywords the CV backs and the gaps. No model call. */
  getImproveKeywords: () => call<ImproveKeywords>("/api/cv/improve/keywords"),
  /** 15 Dec (M49): Luna's rewrite of the summary, every line and the skills list. A paid call that
   *  saves nothing: the page stages the lines the person accepts and "Update CV" saves. */
  improveCv: (body: ImproveIn) => call<ImproveProposal>("/api/cv/improve", { method: "POST", body }),
  /** CV text pasted in rather than uploaded — the way out when a PDF is a scan. */
  parseCv: (text: string) => call<CvProposal>("/api/cv/parse", { method: "POST", body: { text } }),
  /** 6 Dec: the master cover letter, or null when none is saved (it's optional; 20 Dec: a 200 with null). */
  getMasterLetter: () => call<MasterLetter | null>("/api/letter/master"),
  putMasterLetter: (paragraphs: Bullet[]) => call<MasterLetter>("/api/letter/master", { method: "PUT", body: { paragraphs } }),
  deleteMasterLetter: () => call<null>("/api/letter/master", { method: "DELETE" }),
  /** A letter's body paragraphs read from a PDF, DOCX or text file, or from pasted text. Saves nothing. */
  uploadMasterLetter: (file: File) => upload<MasterLetter>("/api/letter/upload", file),
  parseMasterLetter: (text: string) => call<MasterLetter>("/api/letter/parse", { method: "POST", body: { text } }),
  /** CV-10 (23 Nov): the CV in the editor, saved or not, as the pages it prints, with each line's
   *  writing checks. Saves nothing; a half-typed CV comes back with issues rather than an error. */
  previewCv: (cv: MasterCV, opts: { pages?: boolean } = {}) =>
    call<MasterCvPreview>(`/api/cv/preview${opts.pages === false ? "?pages=false" : ""}`, { method: "POST", body: cv }),
  /** CV-11: how the saved CV performs against the recent jobs, by line id and by skill. */
  getCvInsights: () => call<CvInsights>("/api/cv/insights"),
  /** 4 Dec (M9): the CV reviewed against every job its searches scored, with the kept review. Free. */
  cvStrength: () => call<CvStrength>("/api/cv/strength"),
  /** 4 Dec (M9): Luna's review of those numbers — a paid call, so the card asks on a click; `force` rewrites. */
  writeCvReview: (force = false) => call<CvReview>(`/api/cv/strength/review${force ? "?force=true" : ""}`, { method: "POST", body: {} }),

  putSettings: (patch: Partial<Omit<Settings, "inbox">> & { inbox?: { senders: string[] } }) =>
    call<SettingsResponse>("/api/settings", { method: "PUT", body: patch }),
  testProvider: (provider: "llm" | "firecrawl" | "inbox") =>
    call<{ ok: boolean; code?: string; message: string }>(`/api/settings/test/${provider}`, { method: "POST", body: {} }),
  /** 15 Dec (M46): the Feedback button. A message (≤ 2000 characters), a 1–5 rating if given, and the page's path. */
  sendFeedback: (body: { message: string; rating?: number; page?: string }) =>
    call<FeedbackSaved>("/api/feedback", { method: "POST", body }),
};
