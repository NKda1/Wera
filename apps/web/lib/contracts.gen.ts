// Generated from the agent's Pydantic models (packages/schemas/json). Do not edit.
// Regenerate: uv run --project services/agent wera schemas && pnpm --filter web gen:contracts

export type Seniority = "intern" | "graduate" | "junior" | "entry" | "mid" | "senior" | "lead" | "principal";
export type KeywordCategory = "hard_skill" | "methodology" | "tool" | "qualification";
export type BriefTopic = "what_they_do" | "who_they_serve" | "size_or_stage" | "values" | "why_the_role";
export type HookType = "Introduction" | "Core-Metric" | "Company-Mission" | "Industry-Problem" | "Referral";
export type LetterSection = "opening_hook" | "core_value_proposition" | "strategic_alignment_and_culture" | "call_to_action_and_close";
export type ApplicationStatus =
  | "drafting"
  | "ready_for_review"
  | "changes_requested"
  | "approved"
  | "submitted"
  | "interview"
  | "offer"
  | "rejected"
  | "discarded"
  | "withdrawn";
export type DraftStep = "cv" | "letter" | "ats" | "answers";
export type Channel = "board_search" | "email_alert" | "watchlist" | "manual";
export type SearchChannel = "board_search" | "email_alert" | "watchlist";
export type PageSize = "a4" | "us-letter";
export type LineIssue = "weak_verb" | "no_verb" | "no_number" | "too_short" | "too_long";
export type YearMonth = string;
export type SkillLevel = "familiar" | "proficient" | "expert";
export type SectionKind = "intro" | "role" | "requirements" | "nice" | "benefits" | "company" | "process" | "legal" | "other";
export type EmploymentType = "permanent" | "contract" | "graduate" | "internship" | "part_time";
export type RoleFamily =
  | "quantitative"
  | "data"
  | "software"
  | "finance"
  | "consulting"
  | "legal"
  | "marketing"
  | "sales"
  | "operations"
  | "engineering"
  | "health"
  | "other";
export type Fit = "strong" | "good" | "stretch";
export type IntakeChannel = "board_search" | "email_alert" | "watchlist" | "rescore" | "score_more" | "read_previews";
export type RunPhase =
  | "queued"
  | "discovering"
  | "planning"
  | "apis"
  | "harvesting"
  | "searching"
  | "scraping"
  | "feeds"
  | "reading"
  | "collapsing"
  | "filtering"
  | "scoring"
  | "closing"
  | "done";
export type JobStatus = "new" | "shortlisted" | "in_application" | "snoozed" | "rejected" | "hidden" | "closed" | "archived" | "preview";
export type Liveness = "open" | "unverified" | "unreachable" | "gone";
export type Urgency = "today" | "this_week" | "two_weeks" | "older" | "unknown";
export type MoveKind = "qualification" | "tool" | "skill";
export type SkillStatus = "covered" | "quick_win" | "missing";
export type PlanName = "beta" | "standard" | "pro";
export type PostedPrecision = "exact" | "approximate" | "unknown";
export type Recency = "24h" | "7d" | "21d";
export type SecretStatus = "set" | "missing" | "invalid";
export type SuggestionKind = "exclude_term" | "remove_title" | "add_title" | "add_location";
export type UpgradeKind = "new_role" | "add_to_role" | "new_project" | "add_to_project";

/**
 * What `DELETE /account` removed: rows by table, Redis keys and entries, graph threads, and
 * whether the Supabase sign-in went too (false self-hosted, where there is none).
 */
export interface AccountErased {
  authUser: boolean;
  redisKeys: number;
  rows: {
    [k: string]: number;
  };
  threads: number;
}
/**
 * A line that states a number, with the numbers isolated from it.
 */
export interface Achievement {
  bulletId: string;
  metrics: string[];
  text: string;
}
export interface AdminAccount {
  adminBudgetUsd?: number;
  createdAt: string;
  email?: string;
  id: string;
  lastRunAt?: string;
  plan: "beta" | "standard" | "pro";
  role: "user" | "admin";
  spentThisWeekUsd: number;
  weeklyBudgetUsd: number;
}
export interface AdminAudit {
  action: string;
  actor: string;
  at: string;
  detail: {
    [k: string]: unknown;
  };
  id: number;
  target?: string;
}
export interface AdminBalances {
  alerted: string[];
  checkedAt: string;
  rows: BalanceRow[];
}
/**
 * One balance from the six-hourly check (`services.balances`).
 */
export interface BalanceRow {
  daysLeft: number | null;
  fractionLeft: number | null;
  left: number | null;
  low: boolean;
  name: "openrouter" | "firecrawl" | "serper" | "database";
  note: string | null;
  ok: boolean;
  total: number | null;
  unit: "usd" | "credits" | "mb";
}
export interface AdminFeedback {
  account: string;
  at: string;
  email?: string;
  id: number;
  message: string;
  page?: string;
  rating?: number;
}
export interface AdminFeedbackList {
  items: AdminFeedback[];
}
export interface AdminForecast {
  balances: AdminBalances | null;
  rows: ForecastRow[];
}
/**
 * One provider's month: Serper and Firecrawl in credits (against `guard.monthly`), the models in
 * dollars (against the OpenRouter key's credit, from the last balance check).
 */
export interface ForecastRow {
  avgDaily7D: number;
  daysLeft: number | null;
  daysToReset: number;
  left: number | null;
  low: boolean;
  monthToDate: number;
  plan: number | null;
  provider: string;
  unit: "credits" | "usd";
  used7D: number;
  weeklyBudgetUsd: number | null;
}
export interface AdminOverview {
  accounts: AdminAccount[];
  audit: AdminAudit[];
  providers?: AdminProvider[];
  providersNote?: string;
}
/**
 * One provider's row from `wera providers status` (SRCH-33).
 */
export interface AdminProvider {
  answers: number;
  daily?: number;
  openFor: number;
  provider: string;
  usedToday: number;
  why?: string;
}
export interface AnswerItem {
  answer: string | null;
  id: string;
  question: string;
  sensitive: boolean;
  sourceIds: string[];
}
export interface ApiErrorBody {
  error: ErrorDetail;
}
export interface ErrorDetail {
  code: string;
  fields?: {
    [k: string]: string;
  };
  message: string;
}
export interface Application {
  approvedAt?: string;
  changeNote?: string;
  createdAt: string;
  draftStartedAt?: string;
  followUpAt?: string;
  id: string;
  interviewAt?: string;
  jobId: string;
  notes?: string;
  pack?: Pack;
  status: ApplicationStatus;
  submittedAt?: string;
}
export interface Pack {
  analysis?: JobAnalysis;
  answers: AnswerItem[];
  ats: AtsReport;
  company?: CompanyBrief;
  cv: TailoredCV;
  cvFile?: CvFileState;
  letter: CoverLetter;
  optimise?: OptimiseReport;
}
/**
 * The job-description rubric, filled in for the job a pack is written for.
 *
 * Assembled in `nodes.analyse` from three sources so that each part comes from the one that can
 * be trusted with it: the role title and company are WERA's own record of the job, the matrix
 * is `keywords.extract`'s (already held to the post), and only the department, industry,
 * seniority and strategic context are read by `job.analyse`.
 */
export interface JobAnalysis {
  atsKeywordMatrix: KeywordMatrix;
  roleProfile: RoleProfile;
  strategicContext: StrategicContext;
}
/**
 * The post's terms, grouped. The first three are the checkable keywords coverage measures;
 * `soft_skills_and_culture` is display and letter context, and never counted.
 */
export interface KeywordMatrix {
  hardSkills: string[];
  methodologiesAndFrameworks: string[];
  softSkillsAndCulture: string[];
  toolsAndSoftware: string[];
}
export interface RoleProfile {
  companyName: string;
  department: string | null;
  experienceLevel: Seniority | null;
  industryName: string | null;
  targetRoleTitle: string;
}
/**
 * Why this hire exists, in the post's own words. Every field is a verbatim excerpt of the
 * post or null — see `llm_outputs.QuotedContext`, which is what enforces it.
 */
export interface StrategicContext {
  companyInitiativeOrMarket: string | null;
  companyProblemToSolve: string | null;
  companyValueOrPillar: string | null;
  primaryJobRequirement: string | null;
  upcomingCompanyGoal: string | null;
}
export interface AtsReport {
  backedCoverage: number;
  bestScore?: number;
  coverage: number;
  cvVersion?: number;
  formatChecks: FormatCheck[];
  keywords: AtsKeyword[];
  letterCoverage?: number;
  pages: number;
  parts: AtsPart[];
  score?: number;
  suggestedSkills: string[];
}
export interface FormatCheck {
  id: string;
  message: string;
  pass: boolean;
}
export interface AtsKeyword {
  anyOf: string[];
  backedBy?: string;
  category?: KeywordCategory;
  inLetter?: boolean;
  inMasterCv: boolean;
  matched: boolean;
  term: string;
  weight: "required" | "nice";
}
/**
 * One part of the ATS score (ATSC-07): its points out of its share of 100, and why.
 *
 * 20 Nov: a part that can't be measured — the post names no keywords, so there is nothing to
 * count or to show in a line — has `points` None and `max` 0, and the other parts' `max` are
 * rescaled to fill 100 (resume-matcher's `compute_ats_score`, Apache-2.0). It used to score
 * full marks instead, which is the score claiming a measurement it never made. Either way the
 * parts' points add up to the score and their `max` to 100.
 */
export interface AtsPart {
  detail: string;
  id: "keywords" | "evidence" | "alignment" | "structure" | "length";
  label: string;
  max: number;
  points: number | null;
}
/**
 * 18 Nov: what the post and the company's own About page say about it, each item quoted.
 *
 * Items whose quote isn't in its source were dropped before this was saved. `site` is absent
 * when WERA didn't read one, and `site_note` says why: an agency's post, a site whose
 * robots.txt says no, one that couldn't be read, or no site found.
 */
export interface CompanyBrief {
  company: string;
  createdAt: string;
  items: BriefItem[];
  model: string;
  site?: CompanySource;
  siteNote?: string;
}
/**
 * One thing learned about the company, and the words it was learned from.
 */
export interface BriefItem {
  quote: string;
  source: "post" | "site";
  text: string;
  topic: BriefTopic;
}
/**
 * The page a brief read, kept so its quotes can be checked again (and by the letter guard).
 */
export interface CompanySource {
  fetchedAt: string;
  text: string;
  textHash: string;
  url: string;
}
export interface TailoredCV {
  cvVersion: number;
  guard: GuardResult;
  jobId: string;
  omittedBulletIds: string[];
  sections: CvSection[];
  skillGroups: SkillGroup[];
  skills: string[];
  summary: Cited;
}
export interface GuardResult {
  pass: boolean;
  repaired: boolean;
  violations: Violation[];
}
export interface Violation {
  detail: string;
  location: string;
  rule: string;
}
export interface CvSection {
  items: CvItem[];
  kind: "experience" | "projects";
}
export interface CvItem {
  bullets: Cited[];
  roleId: string;
}
export interface Cited {
  composed?: boolean;
  editedByUser?: boolean;
  sourceIds: string[];
  text: string;
}
/**
 * 6 Dec: one line of the skills section, in the master CV's own grouping ("Languages: …").
 */
export interface SkillGroup {
  items: string[];
  label: string;
}
/**
 * What the person chose for this pack's CV file. Absent until they choose something: the
 * file is then WERA's, built from the tailored CV with the default design.
 */
export interface CvFileState {
  editedByUser: boolean;
  theme: string;
}
export interface CoverLetter {
  companyFact: CompanyFact;
  fromMaster?: boolean;
  greeting: string;
  guard: GuardResult;
  hookType?: HookType;
  jobId: string;
  paragraphs: Paragraph[];
  signoff: string;
  wordCount: number;
}
export interface CompanyFact {
  policyQuote: string;
  quote: string;
  siteQuote: string;
}
/**
 * A letter paragraph, and which part of the template it is doing.
 *
 * Both optional, because a letter drafted before the template has no sections to report. A
 * paragraph the person rewrites keeps its section: it is still the opening, or still the close.
 */
export interface Paragraph {
  composed?: boolean;
  editedByUser?: boolean;
  section?: LetterSection;
  sourceIds: string[];
  text: string;
  theme?: string;
}
/**
 * ATSC-10 (22 Nov): what the CV-for-ATS optimiser did on a redraft, saved as the `optimise`
 * document beside the CV version it produced. `score_before` is the redraft as tailored;
 * `score_after` is what the saved CV scores. `stopped` says why it stopped: `no_targets` (no
 * missing keyword the CV backs, or none in a shown role), `no_gain` (a round raised the score
 * by less than `optimise.min_gain`; a round that didn't raise it at all is undone), `max_rounds`,
 * `max_calls`, `error` (the call failed; the CV is as tailored) or `off`.
 */
export interface OptimiseReport {
  calls: number;
  changes: OptimiseChange[];
  refused: OptimiseRefusal[];
  rounds: OptimiseRound[];
  scoreAfter: number;
  scoreBefore: number;
  stopped: "no_targets" | "no_gain" | "max_rounds" | "max_calls" | "error" | "off";
}
/**
 * ATSC-10 (22 Nov): one bullet the optimiser reworded, before and after.
 *
 * `location` is where it was written (`s0.i1.b2`, the review screen's edit target); the screen
 * finds the line by its text, since a line added or removed since moves the indices. `before`
 * is the line as it was, so "Undo this change" can put it back through the per-line edit
 * (G2-02). `source_ids` are the master-CV lines the rewrite cites, the original's first.
 */
export interface OptimiseChange {
  after: string;
  before: string;
  keyword: string;
  location: string;
  reason: string;
  roleId: string;
  sourceIds: string[];
}
/**
 * A rewrite the guard turned down, which left its line as it was.
 */
export interface OptimiseRefusal {
  detail: string;
  keyword: string;
  location: string;
  rule: string;
}
export interface OptimiseRound {
  kept: boolean;
  refused: number;
  rewritten: number;
  round: number;
  scoreAfter: number;
  scoreBefore: number;
  targets: string[];
}
export interface ApplicationJob {
  applyUrl?: string;
  careersUrl?: string;
  company: string;
  /**
   * Whether `company` is the employer or only the board or agency that posted the job
   * (22 Nov; `Job.employer_named`). The review screen, the tracker and the letter's recipient
   * line say "Employer not named" rather than write to eFinancialCareers as if it were hiring.
   */
  employerNamed: boolean;
  fitTotal: number;
  id: string;
  linkedinUrl?: string;
  location: Location;
  remote: ("remote" | "hybrid" | "onsite") | null;
  title: string;
}
export interface Location {
  city?: string;
  country?: string;
  raw: string;
}
export interface ApplicationList {
  items: ApplicationListItem[];
}
export interface ApplicationListItem {
  approvedAt?: string;
  changeNote?: string;
  coverage?: number;
  coverageUnmeasured?: string;
  createdAt: string;
  draft?: DraftProgress;
  draftStartedAt?: string;
  followUpAt?: string;
  fromSummary?: boolean;
  id: string;
  interviewAt?: string;
  job: ApplicationJob;
  jobId: string;
  notes?: string;
  pack?: Pack;
  status: ApplicationStatus;
  submittedAt?: string;
  summaryChars?: number;
}
export interface DraftProgress {
  progress: number;
  step: DraftStep;
}
export interface ApplicationWithJob {
  approvedAt?: string;
  changeNote?: string;
  createdAt: string;
  draft?: DraftProgress;
  draftStartedAt?: string;
  followUpAt?: string;
  fromSummary?: boolean;
  id: string;
  interviewAt?: string;
  job: ApplicationJob;
  jobId: string;
  notes?: string;
  pack?: Pack;
  status: ApplicationStatus;
  submittedAt?: string;
  summaryChars?: number;
}
export interface Ats {
  boardToken: string;
  jobId: string;
  vendor:
    | "greenhouse"
    | "lever"
    | "ashby"
    | "recruitee"
    | "personio"
    | "workable"
    | "smartrecruiters"
    | "teamtailor"
    | "bamboohr"
    | "pinpoint"
    | "gem"
    | "polymer"
    | "un_careers"
    | "taleo"
    | "workday"
    | "successfactors";
}
/**
 * ATSC-08 (20 Nov): the job ad beside the CV, each keyword highlighted where it is.
 *
 * The spans are found by the matcher the ATS report uses (`nodes.ats.term_spans` over
 * `vocab`), on the text the report measures, and each status is read off them — so a keyword
 * counted as matched is one the CV column highlights. `coverage` and `potential_coverage` are
 * the report's weighted sums (required counts double): what is on the CV now, and what would be
 * with every keyword the master CV backs added. `stale` is True when a status differs from the
 * stored report's, which happens only when the matcher has changed since it was stored.
 */
export interface AtsCompare {
  coverage: number;
  cvText: string;
  descriptionStatus: "full" | "partial" | "missing";
  jobId?: string;
  jobText: string;
  keywords: CompareKeyword[];
  language?: string;
  potentialCoverage: number;
  stale: boolean;
}
/**
 * One of the post's keywords, with where it is in the ad and in the CV (ATSC-08).
 *
 * `status` is measured as the ATS report measures it (`AtsCompare`): `matched` is on the CV,
 * `in_cv` is in the master CV but not in this pack, `missing` is in neither — the last two are
 * resume-matcher's "injectable" and "non-injectable".
 */
export interface CompareKeyword {
  anyOf: string[];
  backedBy?: string;
  cvSpans: AtsSpan[];
  jobSpans: AtsSpan[];
  status: "matched" | "in_cv" | "missing";
  term: string;
  weight: "required" | "nice";
}
/**
 * Where one keyword is on a page: `[start, end)` in the text it was found in.
 */
export interface AtsSpan {
  end: number;
  start: number;
}
export interface Bullet {
  id: string;
  tags: string[];
  text: string;
}
export interface CategoryCoverage {
  category: KeywordCategory | "other";
  covered: number;
  missing: number;
  nearCovered: number;
  nearMissing: number;
  nearQuickWins: number;
  quickWins: number;
}
export interface ChannelSummary {
  channel: SearchChannel;
  detail: string;
  enabled: boolean;
  stats: string;
}
/**
 * CV-06: stored separately from the CV and never sent to a model.
 */
export interface Contact {
  address?: string;
  email: string;
  phone?: string;
}
/**
 * 6 Dec: the contact details found on an uploaded CV, read in code from its text before the
 * text is scrubbed for the model (CV-06 unchanged: nothing here is sent to one). Offered beside
 * the proposed CV; saved only when the person keeps them (`PUT /cv/contact`).
 */
export interface ContactProposal {
  email?: string;
  location?: string;
  phone?: string;
}
export interface CoreCompetencies {
  methodologies: string[];
  primaryDomains: string[];
  technicalStack: string[];
}
/**
 * Skill asks — one job asking for one skill — by where the CV stands on them. Counted over
 * asks rather than distinct skills, so a skill twenty jobs want weighs twenty times one that a
 * single job mentions.
 *
 * 20 Nov: `covered`, `quick_wins` and `missing` are the asks of jobs on the list, as before; the
 * `near_*` three are the near misses' asks, plain counts too (0 in the view without them). The
 * page draws a near-miss ask as `NearMissView.near_weight` (0.5) of an ask — the weight the gap
 * list gives a near miss — so the donut's shares are (list + 0.5 × near) over the same sum, and
 * its labels say both counts. Coverage is not lifted for poorly matched jobs: it answers "how
 * much of what's asked does the CV show", which an inflated gap would misstate.
 */
export interface Coverage {
  covered: number;
  missing: number;
  nearCovered: number;
  nearMissing: number;
  nearQuickWins: number;
  quickWins: number;
}
/**
 * One line of the CV as a reader sees it, in reading order. The Word file is written from
 * these and the PDF lint checks against them (ATSC-06), so both follow the file.
 */
export interface CvBlock {
  right?: string;
  t: "heading" | "row" | "bullet" | "body";
  text: string;
}
/**
 * `GET /applications/{id}/cv-file`: the file, what is in it, and what can be done with it.
 * No contact details: those are added when it is rendered.
 */
export interface CvFile {
  blocks: CvBlock[];
  editable: boolean;
  editedByUser: boolean;
  links: string[];
  location?: string;
  name: string;
  pageSize: PageSize;
  theme: string;
  themes: CvTheme[];
  unresolvedRoleIds: string[];
  yaml: string;
}
export interface CvTheme {
  design: string;
  id: string;
  label: string;
  note: string;
}
/**
 * A saved CV file, and the application with its ATS report measured against it.
 */
export interface CvFileSaved {
  application: ApplicationWithJob;
  file: CvFile;
}
/**
 * `GET /cv/insights`: how the saved master CV performs, by line id and by skill.
 */
export interface CvInsights {
  cvVersion: number;
  lines: {
    [k: string]: CvLineInsight;
  };
  readiness: CvReadiness;
  rescoreJobs: number;
  scoreAllowance?: number;
  skills: CvSkillInsight[];
  skillsLimit: number;
  suggestions: CvSkillSuggestion[];
}
/**
 * A saved line's checks, and how many of the recent jobs' keywords it carries.
 */
export interface CvLineInsight {
  figurePrompt?: string;
  issues: LineIssue[];
  jobs: number;
  suggestions: string[];
  terms: string[];
  weakPhrase?: string;
  words: number;
}
/**
 * The header strip: how ready the saved CV is for an ATS, in general rather than per job.
 */
export interface CvReadiness {
  actionShare: number;
  atsAverage?: number;
  jobs: number;
  lines: number;
  listedShare: number;
  numberShare: number;
  packs: number;
  shownShare: number;
  skills: WritingTarget;
  summary: WritingTarget;
  windowDays: number;
}
export interface WritingTarget {
  count: number;
  high: number;
  low: number;
  message: string;
  ok: boolean;
}
/**
 * One skill on the saved list: how many recent jobs ask for it, under any of its spellings.
 */
export interface CvSkillInsight {
  category?: KeywordCategory;
  jobs: number;
  name: string;
}
/**
 * A skill to add: a quick win from Upskills (UPSK-03) — the posts ask for it and a line of the
 * CV already shows it, but the skills list doesn't name it.
 */
export interface CvSkillSuggestion {
  category?: KeywordCategory;
  evidence?: string;
  jobs: number;
  line: string;
  term: string;
}
/**
 * Why the file can't be rendered, where the person can find it.
 */
export interface CvIssue {
  column?: number;
  line?: number;
  message: string;
  where?: string;
}
export interface CvLine {
  text: string;
  where: string;
}
/**
 * How one master-CV line reads (ATSC-09's checks, for the master CV). Suggestions only.
 */
export interface CvLineCheck {
  figurePrompt?: string;
  issues: LineIssue[];
  suggestions: string[];
  weakPhrase?: string;
  words: number;
}
/**
 * The file rendered as page images, for the editor. Issues instead when it won't render.
 */
export interface CvPreview {
  issues: CvIssue[];
  pages: string[];
}
export interface CvProfile {
  coreCompetencies: CoreCompetencies;
  cvVersion: number;
  identity: Identity;
  judged: boolean;
  potentialNarrativeBridges: NarrativeBridges;
  professionalHistory: RoleHistory[];
}
export interface Identity {
  applicantCity: string | null;
  applicantLinkedinUrl: string | null;
  applicantName: string;
  applicantPortfolioUrl: string | null;
  applicantState: string | null;
}
/**
 * `addressed_gaps` is not here: a gap is a gap against a particular post, so it belongs to
 * the pack written for one, not to the CV.
 */
export interface NarrativeBridges {
  strongestCrossFunctionalTrait: Trait | null;
}
export interface Trait {
  bulletIds: string[];
  trait: string;
}
export interface RoleHistory {
  companyName: string;
  duration: string;
  impliedAchievements: ImpliedAchievement[];
  quantifiableAchievements: Achievement[];
  roleId: string;
  roleTitle: string;
  utilizedToolsAndFrameworks: string[];
}
/**
 * A line that implies a result without a number — for the applicant to quantify, if true.
 */
export interface ImpliedAchievement {
  bulletId: string;
  phrase: string;
}
/**
 * `POST /cv/parse`: the proposed CV and the contact details found on it (CV-03).
 */
export interface CvProposal {
  contact?: ContactProposal;
  cv: MasterCV;
  readBy: "model" | "rules";
}
export interface MasterCV {
  education: Education[];
  experience: Role[];
  languages: Language[];
  person: Person;
  projects: Role[];
  skills: Skill[];
  summary?: Summary;
  version: number;
}
export interface Education {
  degree: string;
  end?: YearMonth;
  id: string;
  institution: string;
  notes?: Bullet[];
  start?: YearMonth;
}
export interface Role {
  bullets: Bullet[];
  end: YearMonth | ("present" | "");
  id: string;
  location?: string;
  org: string;
  start: YearMonth | "";
  title: string;
}
export interface Language {
  level: string;
  name: string;
}
export interface Person {
  headline?: string;
  links: Link[];
  location: string;
  name: string;
}
export interface Link {
  label: string;
  url: string;
}
export interface Skill {
  aliases?: string[];
  group?: string;
  level?: SkillLevel;
  name: string;
}
export interface Summary {
  generated?: boolean;
  id: string;
  text: string;
}
/**
 * Luna's read of the numbers (`cv.review`), kept per CV and strength version.
 *
 * 6 Dec (M25): a one-sentence `diagnosis` and up to three `fixes`, each tied to a counted reason.
 * `text` is the two joined, for readers of the 4 Dec shape and for reviews kept from before.
 */
export interface CvReview {
  createdAt: string;
  diagnosis?: string;
  fixes: ReviewFix[];
  model: string;
  text: string;
  version: string;
}
/**
 * 6 Dec (M25): one thing to change on the CV, tied to a reason WERA counted.
 */
export interface ReviewFix {
  action: string;
  area: string;
  reason: string;
  term?: string;
}
/**
 * `GET /cv/strength`. `jobs` 0 means no scored jobs in the window yet: nothing to review.
 */
export interface CvStrength {
  cvVersion: number;
  fromPrevious: boolean;
  gaps: StrengthGap[];
  jobs: number;
  parts: StrengthPart[];
  previousCvVersion?: number;
  previousScore?: number;
  reasons: StrengthReason[];
  rescoring: boolean;
  review?: CvReview;
  reviewStale: boolean;
  score?: number;
  searches: StrengthSearch[];
  staleJobs: number;
  strongAt: number;
  strongShare?: number;
  version: string;
  windowDays: number;
}
/**
 * A keyword the jobs ask for and the CV doesn't show, from the Upskills report.
 */
export interface StrengthGap {
  jobs: number;
  line?: string;
  requiredShare?: number;
  share?: number;
  status: "quick_win" | "missing";
  term: string;
}
/**
 * One fit sub-score averaged over the jobs (0–10). `weakest` marks the lowest.
 */
export interface StrengthPart {
  label: string;
  part: "core" | "adjacent" | "experience" | "eligibility";
  score: number;
  weakest: boolean;
}
/**
 * 6 Dec (M25): a reason counted in code over the window's jobs, e.g. "3+ years of experience"
 * asked by 41 of 179. Only reasons that apply to at least a tenth of the jobs are kept.
 */
export interface StrengthReason {
  jobs: number;
  kind: "years" | "right_to_work" | "vetting" | "seniority" | "degree" | "rough";
  label: string;
}
/**
 * One search title's jobs: how the CV does on what that search finds.
 */
export interface StrengthSearch {
  bestJobId?: string;
  bestJobTitle?: string;
  bestScore?: number;
  jobs: number;
  score: number;
  strongShare: number;
  title: string;
}
export interface CvVersion {
  clearedJobs: number;
  version: number;
}
export interface DescriptionBlock {
  items?: string[];
  t: "p" | "ul" | "ol" | "h";
  text?: string;
}
export interface DescriptionSection {
  blocks: DescriptionBlock[];
  fold: boolean;
  heading: string | null;
  kind: SectionKind;
}
/**
 * The description laid out to read (`domain.description`), computed from `description_md`
 * in code. `description_md` itself stays as it arrived, because the fit score's cache key
 * (`fit.job_hash`) reads it, and re-flowing it would make every score look stale.
 */
export interface DescriptionView {
  facts: JobFact[];
  of: string;
  sections: DescriptionSection[];
  version: number;
}
/**
 * One key fact about a job, in the post's own words: "Contract: Permanent", "Experience: 7+
 * years of finance experience". Read off the post in code, never written by a model.
 */
export interface JobFact {
  label: string;
  value: string;
}
/**
 * The degree a post asks for, as it says it (UPSK-05, 20 Nov). Degrees were keywords before
 * this — "Bachelor’s Degree" and "Business Administration" were shown as skills to acquire to a
 * CV with a BSc in Economics. `domain.degrees.meets` judges this against the CV's education.
 */
export interface EducationAsk {
  level: "none" | "bachelor" | "master" | "phd" | "professional";
  required: boolean;
  subjects: string[];
}
/**
 * UPSK-05 (20 Nov): the degrees the jobs ask for against the CV's education. Degrees are
 * judged here, in code (`domain.degrees`), and never listed as skills.
 */
export interface EducationDemand {
  cvLevel: string;
  field?: string;
  gapExamples: UpskillJob[];
  jobsAsking: number;
  levelGaps: number;
  levels: LevelDemand[];
  met: number;
  nearMisses: number;
  programmes: Programme[];
  subjectGaps: number;
}
export interface UpskillJob {
  company: string;
  id: string;
  title: string;
}
/**
 * How many of the jobs asking for a degree ask for this level, and whether the CV has it.
 */
export interface LevelDemand {
  jobs: number;
  level: "bachelor" | "master" | "phd";
  met: boolean;
  share: number;
}
/**
 * A programme employers in the person's field name: from the postings, counted, or from the
 * starter list (`config/degrees.yaml`) while the postings have named too few.
 */
export interface Programme {
  mentions: number;
  name: string;
  source: "postings" | "starter";
}
export interface Estimate {
  companies: number;
  credits: number;
  demo: boolean;
  pages: number;
  queries: number;
  usd: number;
}
export interface FamilyOption {
  key: RoleFamily;
  label: string;
}
/**
 * How many jobs of one role family (UPSK-07, 21 Nov): "Quantitative roles", 6.
 */
export interface FamilyShare {
  family: string;
  jobs: number;
  label: string;
  nearMisses: number;
}
/**
 * 19 Dec: a role family the CV points to, for onboarding's "Roles you fit" (`role_family.suggest`).
 * `evidence` is the CV lines that back it (role, project and degree titles), in CV order.
 */
export interface FamilySuggestion {
  evidence: string[];
  family: RoleFamily;
  fit: Fit;
  label: string;
}
export interface FeedbackSaved {
  at: string;
  id: number;
}
/**
 * Sub-scores as produced by the scoring model. The total is never model output (MATCH-04).
 */
export interface FitEvidence {
  adjacent: SubScore;
  core: SubScore;
  culture: string[];
  cvBulletIds: string[];
  education?: EducationAsk;
  eligibility: SubScore;
  experience: SubScore;
  jobQuote: string;
  keywords: JobKeyword[];
  model: string;
  reason: string;
  rubric: string | null;
}
export interface SubScore {
  cvBulletIds: string[];
  jobQuote: string;
  score: number;
}
export interface JobKeyword {
  anyOf: string[];
  category?: KeywordCategory;
  term: string;
  weight: "required" | "nice";
}
export interface FitReport {
  adjacent: SubScore;
  core: SubScore;
  culture: string[];
  cvBulletIds: string[];
  education?: EducationAsk;
  eligibility: SubScore;
  experience: SubScore;
  freshness: number;
  jobId: string;
  jobQuote: string;
  keywords: JobKeyword[];
  model: string;
  reason: string;
  roughOnly: boolean;
  rubric: string | null;
  stale: boolean;
  total: number;
}
export interface FitWeights {
  adjacent: number;
  core: number;
  eligibility: number;
  experience: number;
  freshness: number;
}
/**
 * SRCH-25: the run that first added a job — written once, when the job is inserted.
 *
 * What the Jobs screen's "New" tag and its origin label ("Search 11 Nov") read. It replaces a
 * single list of the last run's job ids, which every run overwrote — so a job lost its "new"
 * mark the moment any other run finished, inbox and watchlist runs included, whether or not
 * anyone had looked at it.
 */
export interface FoundBy {
  at: string;
  channel: Channel;
  runId?: string;
}
export interface FoundCounts {
  board: number;
  inbox: number;
  total: number;
  watchlist: number;
}
/**
 * Where a preview no job API found came from (21 Nov, SRCH-22): a posting link the hunter took
 * off a page of jobs, or an aggregator's copy of one job. The job APIs' previews have `via`
 * instead.
 */
export interface FoundOn {
  employerKnown: boolean;
  kind: "posting" | "copy";
  page?: string;
  site: string;
}
/**
 * A keyword the jobs ask for that the CV doesn't show anywhere: worked in only when ticked.
 */
export interface ImproveGap {
  jobs: number;
  term: string;
}
/**
 * `GET /cv/improve/keywords`: what Luna may work into the CV — the backed terms, offered by
 * default — and the gaps, offered as a checklist the person ticks only where they're true.
 */
export interface ImproveKeywords {
  backed: ImproveTerm[];
  gaps: ImproveGap[];
  jobs: number;
}
/**
 * A keyword the jobs ask for that the CV backs: a quick win (a line shows it, the skills list
 * doesn't) or a skill the list names. `where` is the line or list that shows it.
 */
export interface ImproveTerm {
  jobs: number;
  status: "quick_win" | "listed";
  term: string;
  where: string;
}
/**
 * One bullet Luna changed, by its id (CV-04: the id stays), with the role or project it's under.
 */
export interface ImproveLine {
  after: string;
  before: string;
  id: string;
  keywords: string[];
  roleId: string;
}
/**
 * What Luna changed, line by line; unchanged lines are left out. `unused` are the keywords she
 * was allowed and didn't work in anywhere. Saves nothing: the page stages the accepted lines.
 */
export interface ImproveProposal {
  lines: ImproveLine[];
  model: string;
  skills?: ImproveSkills;
  summary?: ImproveSummary;
  unused: string[];
}
/**
 * The skills list tidied: deduplicated, cased and ordered, with any keywords `added`. Every name
 * in `after` is a skill in `before` (the same name up to case, spaces, dots and hyphens) or in `added`.
 */
export interface ImproveSkills {
  added: string[];
  after: string[];
  before: string[];
}
export interface ImproveSummary {
  after: string;
  before: string;
  keywords: string[];
}
export interface InboxSettings {
  address?: string;
  emailsThisWeek: number;
  folder: string;
  label: string;
  lastCheckedAt: string | null;
  senders: string[];
}
export interface IndustryOption {
  code: string;
  label: string;
}
export interface IntakeRun {
  batchSize: number;
  channel: IntakeChannel;
  creditsSaved: number;
  creditsUsed: number;
  detail: string | null;
  done: number;
  errors: RunError[];
  fallbackPages: number;
  finishedAt?: string;
  id: string;
  localPages: number;
  log: RunStep[];
  newJobs: number;
  phase: RunPhase;
  previews?: PreviewReadTally;
  progress: number;
  queries: number;
  queued: number;
  refusals: string[];
  results: number;
  stageProgress: number;
  startedAt: string;
  status: "queued" | "running" | "succeeded" | "partial" | "failed" | "cancelled";
  total: number;
}
export interface RunError {
  code: string;
  message: string;
}
/**
 * One finished step of a run, as the run panel lists it (UX-01, 17 Nov).
 */
export interface RunStep {
  at: string;
  message: string;
  ms: number | null;
  phase: RunPhase;
}
/**
 * 23 Nov: what a bulk preview read (`read_previews`) came to, for the toast that ends it —
 * "Read 10: 7 added to your list, 2 under your bar, 1 couldn't be read". `read` is every preview
 * it tried; the rest add up to it once the run has finished.
 */
export interface PreviewReadTally {
  added: number;
  hidden: number;
  read: number;
  underBar: number;
  unread: number;
  unscored: number;
}
/**
 * What an international organisation's own system says about a post (SRCH-34).
 */
export interface InternationalPost {
  family?: string;
  grade?: string;
  org: string;
  recruitment?: "international" | "local";
}
export interface Job {
  applyUrl?: string;
  ats?: Ats;
  closedAt?: string;
  closesAt?: string;
  company: string;
  dedupeKey: string;
  descriptionClipped: boolean;
  descriptionMd: string | null;
  descriptionSource?: "pasted";
  descriptionStatus: "full" | "partial" | "missing";
  descriptionView?: DescriptionView;
  /**
   * Whether `company` is the employer (22 Nov). Reed gives "eFinancialCareers" as the
   * employer of the posts it carries for that board, and the posts say only "a leading
   * financial institution": the card read "Trade Operations Analyst — eFinancialCareers". A
   * board or agency WERA knows (`dedupe.is_intermediary`), or a hunted link's site when
   * nothing named the employer (`FoundOn.employer_known`), is the poster, never the employer.
   * `company` stays the poster, so dedupe keys, same-posting merges and the letter's rule for a
   * board's post (`tailor.job_header`) are unchanged; what shows the employer reads this.
   */
  employerNamed: boolean;
  firstSeen: string;
  foundBy?: FoundBy;
  foundOn?: FoundOn;
  hiddenReason?: string;
  id: string;
  international?: InternationalPost;
  language: string;
  lastCheckedAt?: string;
  lastConfirmedAt?: string;
  lastSeen: string;
  linkedinUrl?: string;
  location: Location;
  outsidePlaces?: boolean;
  postedAt?: string;
  postedBy?: string;
  postedPrecision: "exact" | "approximate" | "unknown";
  previewMatch?: number;
  remote: ("remote" | "hybrid" | "onsite") | null;
  salary?: Salary;
  seenAt?: string;
  seniority?: Seniority;
  snoozedUntil?: string;
  sources: JobSource[];
  status: JobStatus;
  summary?: JobSummary;
  title: string;
  via?: string;
  viaUrl?: string;
}
export interface Salary {
  currency: string;
  max?: number;
  min?: number;
  period: "year" | "month" | "day" | "hour";
}
export interface JobSource {
  channel: Channel;
  detail: string;
  seenAt: string;
}
/**
 * `job.summary` (18 Nov), written on click and kept until the post changes. Every item was
 * checked against the post in code; the ones whose words or numbers aren't in it were dropped.
 */
export interface JobSummary {
  createdAt: string;
  duties: string[];
  gist: string;
  jobHash: string;
  model: string;
  mustHaves: string[];
  niceToHaves: string[];
  perks: string[];
  watchOuts: string[];
}
export interface JobList {
  items: ScoredJob[];
  next: null;
  possiblyClosed: number;
}
export interface ScoredJob {
  applyUrl?: string;
  ats?: Ats;
  closedAt?: string;
  closesAt?: string;
  company: string;
  dedupeKey: string;
  descriptionClipped: boolean;
  descriptionMd: string | null;
  descriptionSource?: "pasted";
  descriptionStatus: "full" | "partial" | "missing";
  descriptionView?: DescriptionView;
  /**
   * Whether `company` is the employer (22 Nov). Reed gives "eFinancialCareers" as the
   * employer of the posts it carries for that board, and the posts say only "a leading
   * financial institution": the card read "Trade Operations Analyst — eFinancialCareers". A
   * board or agency WERA knows (`dedupe.is_intermediary`), or a hunted link's site when
   * nothing named the employer (`FoundOn.employer_known`), is the poster, never the employer.
   * `company` stays the poster, so dedupe keys, same-posting merges and the letter's rule for a
   * board's post (`tailor.job_header`) are unchanged; what shows the employer reads this.
   */
  employerNamed: boolean;
  evergreen: boolean;
  firstSeen: string;
  fit: FitReport;
  foundBy?: FoundBy;
  foundOn?: FoundOn;
  hiddenReason?: string;
  id: string;
  industry?: LearnedRank;
  international?: InternationalPost;
  language: string;
  lastCheckedAt?: string;
  lastConfirmedAt?: string;
  lastSeen: string;
  learned?: LearnedRank;
  linkedinUrl?: string;
  liveness: Liveness;
  location: Location;
  outsidePlaces?: boolean;
  possiblyClosed: boolean;
  postedAt?: string;
  postedBy?: string;
  postedPrecision: "exact" | "approximate" | "unknown";
  previewMatch?: number;
  remote: ("remote" | "hybrid" | "onsite") | null;
  salary?: Salary;
  seenAt?: string;
  seniority?: Seniority;
  snoozedUntil?: string;
  sources: JobSource[];
  status: JobStatus;
  summary?: JobSummary;
  title: string;
  urgency: Urgency;
  via?: string;
  viaUrl?: string;
}
/**
 * MATCH-12: how far a job moved in the order, and why. Never part of `fit.total`.
 */
export interface LearnedRank {
  adjustment: number;
  reason: string;
}
/**
 * What kind of job the person wants (PRF-07). `answered_at` is set when it is saved.
 */
export interface JobPreferences {
  answeredAt: string | null;
  countries: string[];
  dealBreakers: string[];
  employmentTypes: EmploymentType[];
  families: RoleFamily[];
  industries: string[];
  relocate: boolean | null;
  remote: ("any" | "remote_only" | "no_remote") | null;
  seniority: Seniority[];
}
/**
 * 4 Dec (M13): `POST /jobs/{id}/translate` — the ad in `to`, as Markdown. `from` is the language
 * WERA read the ad as (`normalise.detect_language`); `cached` is True when the kept translation
 * was served and no model was called.
 */
export interface JobTranslationOut {
  cached: boolean;
  from: string;
  text: string;
  to: "en" | "de" | "fr" | "es";
}
/**
 * SRCH-27: what "Clear jobs" removed — or, before it runs, what it would remove.
 */
export interface JobsCleared {
  applications: number;
  documents: number;
  jobs: number;
}
/**
 * The switches in force: config/wera.yaml's, with an admin's override over them (`services.kill`).
 */
export interface KillSwitches {
  crawler: boolean;
  harvest: boolean;
  providers: string[];
  providersOff: string[];
  scoring: boolean;
  search: boolean;
  setAt: string | null;
  setBy: string | null;
}
/**
 * What a regenerated profile would do to one list field (PRF-04).
 */
export interface ListDiff {
  added: string[];
  kept: string[];
  removed: string[];
}
export interface LocalTerm {
  language: string;
  term: string;
  title: string;
}
export interface Market {
  boards: string[];
  country: string;
  languages: string[];
  proposed: string[];
  searchTerms: LocalTerm[];
}
/**
 * `POST /cv/preview`: the master CV in the editor as page images, and how its lines read.
 * Issues instead of pages when it won't render — a half-typed CV is not a failure.
 */
export interface MasterCvPreview {
  issues: CvIssue[];
  lines: {
    [k: string]: CvLineCheck;
  };
  pages: string[];
  skills?: WritingTarget;
  summary?: WritingTarget;
}
export interface MasterLetter {
  paragraphs: Bullet[];
  savedAt: string;
  version: number;
}
export interface NavCounts {
  demoMode: boolean;
  jobs: number;
  review: number;
}
/**
 * A job the CV nearly matched (UPSK-06): a title the filter dropped, read for what it asks.
 * `job_id` when it is a saved (hidden) job; else `url`, the API's link to it.
 */
export interface NearMissJob {
  company: string;
  jobId?: string;
  title: string;
  url?: string;
}
/**
 * UPSK-06 (20 Nov): the gaps and the degree asks with the jobs the CV nearly matched counted
 * in — at half a scored job's weight — beside the report's own, which count scored jobs only. The
 * page's "Include near misses" switch picks between them.
 *
 * Amended 20 Nov: the view carries its own chart data and quick wins too, under the report's
 * own field names, so the page reads either view the same way and the switch moves the charts
 * as well as the table (the user, 20 Nov: "the bar charts and pie charts" didn't move while the
 * table's "nearly matched" counts did). `jobs_considered` is the scored jobs, as on the report —
 * a near miss is never called a job on the list — and `near_misses` how many were read.
 */
export interface NearMissView {
  byCategory: CategoryCoverage[];
  coverage: Coverage1;
  demand: SkillDemand[];
  education?: EducationDemand;
  jobsConsidered: number;
  missing: Upskill[];
  nearMisses: number;
  nearWeight: number;
  nextMoves: NextMove[];
  quickWins: QuickWin[];
}
/**
 * Skill asks — one job asking for one skill — by where the CV stands on them. Counted over
 * asks rather than distinct skills, so a skill twenty jobs want weighs twenty times one that a
 * single job mentions.
 *
 * 20 Nov: `covered`, `quick_wins` and `missing` are the asks of jobs on the list, as before; the
 * `near_*` three are the near misses' asks, plain counts too (0 in the view without them). The
 * page draws a near-miss ask as `NearMissView.near_weight` (0.5) of an ask — the weight the gap
 * list gives a near miss — so the donut's shares are (list + 0.5 × near) over the same sum, and
 * its labels say both counts. Coverage is not lifted for poorly matched jobs: it answers "how
 * much of what's asked does the CV show", which an inflated gap would misstate.
 */
export interface Coverage1 {
  covered: number;
  missing: number;
  nearCovered: number;
  nearMissing: number;
  nearQuickWins: number;
  quickWins: number;
}
/**
 * One skill the posts ask for, whatever the CV says about it — what the Upskills chart of
 * the most-asked skills draws, coloured by `status` (17 Nov).
 *
 * 20 Nov: each row says where its demand comes from — `jobs` on the list and `near_misses` the CV
 * nearly matched, plain counts that always add up to the jobs asking — and how much it matters:
 * `importance` from the jobs on the list, `near_importance` from the near misses. A job weighs
 * its `upskills.lift` (1 for a strong match, up to 2 for a poor one) and a near miss half that,
 * except for a skill the CV lists (`covered`), which weighs its plain count: a skill already
 * on the CV isn't what a poor match teaches. The chart draws and orders by the two
 * importances, stacked; its labels and tooltips give the counts.
 */
export interface SkillDemand {
  category?: KeywordCategory;
  importance: number;
  jobs: number;
  nearImportance: number;
  nearMisses: number;
  poor: number;
  share: number;
  status: SkillStatus;
  term: string;
}
/**
 * One skill the CV doesn't show, and how much the person's market wants it.
 */
export interface Upskill {
  category?: KeywordCategory;
  closeTo: string[];
  evidence?: string;
  examples: UpskillJob[];
  families: FamilyShare[];
  familyNote?: string;
  jobs: number;
  merged: string[];
  nearMissExamples: NearMissJob[];
  nearMisses: number;
  outsideField: boolean;
  poor: number;
  previous: number;
  recent: number;
  requiredShare: number;
  score: number;
  share: number;
  spellings: string[];
  term: string;
  trend: "new" | "rising" | "steady" | "falling";
}
/**
 * One of the report's top gaps as a next step (UPSK-08, 23 Nov), built in code from the gap
 * list (`upskills.next_moves`): its kind, how much it matters, what would close it (the analyst's
 * evidence, once it has labelled the term), and who asks.
 */
export interface NextMove {
  askedBy: string[];
  category?: KeywordCategory;
  evidence?: string;
  familyNote?: string;
  jobs: number;
  kind: MoveKind;
  nearMisses: number;
  outsideField: boolean;
  score: number;
  term: string;
}
/**
 * A skill the posts ask for that the CV backs in a line but doesn't list as a skill: the
 * cheapest point on the ATS score (ATSC-07), and only the person can decide to claim it.
 */
export interface QuickWin {
  category?: KeywordCategory;
  evidence?: string;
  importance: number;
  inSkills: boolean;
  jobs: number;
  line: string;
  merged: string[];
  nearMisses: number;
  share: number;
  term: string;
}
/**
 * What the Job Type QA offers: the role families and the industries, with their labels. Read
 * from the agent so the form can't drift from what it validates against.
 */
export interface PersonaOptions {
  families: FamilyOption[];
  industries: IndustryOption[];
}
/**
 * SRCH-11: a country the profile can target, and what would search it there.
 *
 * Offered whether or not a reviewed board covers it — the open web search reaches every one,
 * and the job APIs most — so the picker is no longer limited to where the boards happen to be.
 */
export interface PlaceOption {
  boards: string[];
  code: string;
  feeds: string[];
  main: boolean;
  name: string;
  region: string;
  searched: boolean;
}
/**
 * The account's plan, its effective limits (`services.plans.plan_limits`) and what it has used.
 * `applies` is false self-hosted (and for the local account): then the limits are the platform's, and
 * the searches and Serper caps are None (none).
 */
export interface PlanUsage {
  adminBudget: boolean;
  applies: boolean;
  changedAt?: string;
  firecrawlPerWeek: number;
  firecrawlThisWeek: number;
  plan: PlanName;
  scoresPerDay: number;
  scoresToday: number;
  searchesPerDay?: number;
  searchesToday: number;
  serperPerMonth?: number;
  serperThisMonth?: number;
  spentThisWeekUsd: number;
  weeklyBudgetUsd: number;
}
/**
 * One search the Strategist will send (SRCH-20, stage 1). Built in code from the parsed CV and
 * the profile, never by a model, and stored on the plan so the queries a search used can be read
 * back — and so a new CV, which makes a new plan, can never search with the last CV's words.
 */
export interface PlannedQuery {
  domain?: string;
  gl: string;
  hl: string;
  page: number;
  q: string;
  source: "open" | "board";
  tier: number;
  title: string;
  variants: string[];
}
/**
 * 21 Nov: where a preview's match (`Job.preview_match`) becomes a label on the Jobs screen —
 * Strong at `strong` and above, Good at `good` and above, else Possible (`scoring.preview_label`).
 * Sent with the previews so the screen and the agent can't disagree on a label.
 */
export interface PreviewCutoffs {
  good: number;
  strong: number;
}
/**
 * `POST /jobs/{id}/read` (21 Nov): the preview, read in full. `job` is it scored, on the
 * shortlist; or, when reading it in full showed the hard filters hide it, `job` is null and
 * `hidden_reason` says why. `original`: its employer's own ad was found and read — false when it
 * was scored on the job API's summary alone, rough-only (MATCH-04).
 */
export interface PreviewRead {
  hiddenReason?: string;
  job?: ScoredJob;
  original: boolean;
}
export interface ProfileChannels {
  boardSearch: boolean;
  inbox: boolean;
  watchlist: boolean;
}
/**
 * A proposed profile and what it would change. Nothing is saved until the person PUTs it.
 */
export interface ProfileProposalResult {
  cvVersion: number;
  diff: {
    [k: string]: ListDiff | ScalarDiff;
  };
  proposed: SearchProfile;
}
export interface ScalarDiff {
  from: string;
  to: string;
}
export interface SearchProfile {
  channels: ProfileChannels;
  cityScope: "first" | "only";
  countries: string[];
  exclude: string[];
  generatedFromCvVersion: number;
  locations: string[];
  recency: Recency;
  remote: "any" | "remote_only" | "no_remote";
  seniority: Seniority[];
  sites: string[];
  skills: string[];
  titles: string[];
  updatedAt: string;
}
export interface RunIds {
  runIds: string[];
}
/**
 * `PUT /profile`'s answer: the profile, and what it changed on the list when "where" moved.
 */
export interface SavedProfile {
  channels: ProfileChannels;
  cityScope: "first" | "only";
  countries: string[];
  exclude: string[];
  generatedFromCvVersion: number;
  locations: string[];
  recency: Recency;
  refiltered: WhereChange | null;
  remote: "any" | "remote_only" | "no_remote";
  seniority: Seniority[];
  sites: string[];
  skills: string[];
  titles: string[];
  updatedAt: string;
}
/**
 * What saving a new "where" did to the jobs already found (16 Nov): the list responds at once,
 * rather than at the next search. `shown` came back from hiding; `hidden` are hidden now.
 */
export interface WhereChange {
  hidden: number;
  shown: number;
}
/**
 * The scheduled job search: when the Strategist and the Harvester run without being asked.
 */
export interface SearchSchedule {
  creditsThisWeek?: number;
  cron: string;
  enabled: boolean;
  googleSearchesLeftToday?: number;
  googleSearchesPerDay?: number;
  lookupsLeftToday?: number;
  lookupsPerDay?: number;
  nextRunAt?: string;
  weeklyCreditCap?: number;
}
export interface SecretsStatus {
  firecrawl: SecretStatus;
  inbox: SecretStatus;
  llm: SecretStatus;
  serper: "set" | "missing" | "invalid";
}
export interface Settings {
  baseUrl: string;
  cvPages: 1 | 2;
  dailyScoreLimit: boolean;
  demoMode: boolean;
  emailDigest: boolean;
  inbox: InboxSettings;
  language: "en" | "de" | "fr" | "es";
  learnedRanking: boolean;
  models: TierModels;
  redactContact: boolean;
  scheduledIntake: boolean;
  searchSchedule: SearchSchedule;
  showPreviewsOutsidePlaces: boolean;
  spentThisWeekUsd: number;
  upskillsSummaryAuto: boolean;
  weeklyBudgetUsd: number;
  weights: FitWeights;
}
export interface TierModels {
  fast: string;
  scoring: string;
  select: string;
  writing: string;
}
export interface SettingsResponse {
  allowClearJobs: boolean;
  baseUrl: string;
  cvPages: 1 | 2;
  dailyScoreLimit: boolean;
  demoMode: boolean;
  emailDigest: boolean;
  inbox: InboxSettings;
  language: "en" | "de" | "fr" | "es";
  learnedRanking: boolean;
  llmLastCheckedAt?: string;
  llmProvider: string;
  maxScoredPerDay: number;
  models: TierModels;
  redactContact: boolean;
  scheduledIntake: boolean;
  searchSchedule: SearchSchedule;
  secrets: SecretsStatus;
  showPreviewsOutsidePlaces: boolean;
  spentThisWeekUsd: number;
  upskillsSummaryAuto: boolean;
  weeklyBudgetUsd: number;
  weights: FitWeights;
}
/**
 * 21 Dec (page speed): what the Jobs screen needs above its list — the searches running and the
 * channels — read in a few statements, so the list needn't wait for the whole `ShortlistMeta`.
 */
export interface ShortlistHead {
  activeRunIds: string[];
  channels: ChannelSummary[];
}
export interface ShortlistMeta {
  activeRunIds: string[];
  awaiting: Job[];
  awaitingScore: number;
  channels: ChannelSummary[];
  findMoreSize: number;
  found: FoundCounts;
  hidden: Job[];
  hiddenTotal: number;
  nearMisses: number;
  previewCutoffs?: PreviewCutoffs;
  previews: Job[];
  previewsOutside: number;
  previewsTotal: number;
  rejected: number;
  scoreCapMessage: string | null;
  showPreviewsOutsidePlaces: boolean;
  snoozed: number;
  staleScores: number;
}
export interface SiteOption {
  countries: string[];
  declined: boolean;
  discoveredOn?: string;
  domain: string;
  examples: string[];
  matched?: string;
  name: string;
  proposed: boolean;
  region: string;
  reviewed: boolean;
  robotsOk?: boolean;
}
/**
 * MATCH-13: a change to the search profile that the person's decisions point at. Nothing
 * changes until they accept it (PRF-04).
 */
export interface Suggestion {
  evidence: number;
  id: string;
  kind: SuggestionKind;
  message: string;
  value: string;
}
export interface SuggestionList {
  decisions: number;
  items: Suggestion[];
}
export interface TargetMatrix {
  cvVersion: number;
  field: string;
  generatedAt: string;
  markets: Market[];
  model: string;
  profileKey: string;
  queries: PlannedQuery[];
}
export interface TestResult {
  code?: string;
  message: string;
  ok: boolean;
}
/**
 * The bullets and skills Luna wrote from the paragraph. `role_id` is the role they go under
 * (absent for a new entry: the web gives it an id when it is staged).
 */
export interface UpgradeProposal {
  bullets: string[];
  kind: UpgradeKind;
  model: string;
  roleId?: string;
  skills: UpgradeSkill[];
}
export interface UpgradeSkill {
  group?: string;
  name: string;
}
/**
 * The Upskills page's AI summary (3 Dec): the easiest wins to add to the master CV and how far
 * each would lift ATS coverage. Written once per report version and kept; showing it again costs
 * nothing. Separate from `UpskillsReport.summary`, the analyst's overview.
 */
export interface UpskillsAiSummary {
  baselinePct: number;
  combinedUpliftPts: number;
  createdAt: string;
  model: string;
  overview: string;
  version: string;
  wins: UpskillsWin[];
}
/**
 * One of the AI summary's easiest wins (3 Dec). The model writes `action` and `where_on_cv`;
 * `uplift_pts` is always code's (`upskills.ats_uplift`), never the model's guess.
 */
export interface UpskillsWin {
  action: string;
  jobs: number;
  status: "quick_win" | "missing";
  term: string;
  upliftPts: number;
  whereOnCv: string;
}
/**
 * `GET /upskills/summary`: the kept summary for the current report, or none yet (3 Dec).
 */
export interface UpskillsAiSummaryState {
  stale: boolean;
  summary?: UpskillsAiSummary;
}
/**
 * Luna's suggested bullet (4 Dec, M7): one line describing how the person used `term`, for the
 * role `role_id` on the master CV. A suggestion only — the page shows it editable and saves it
 * as a new bullet in the chosen role when the person presses Save. No metric, employer or tool
 * the CV doesn't already name (the validator's rule).
 */
export interface UpskillsLine {
  line: string;
  model: string;
  roleId: string;
  term: string;
}
export interface UpskillsReport {
  byCategory: CategoryCoverage[];
  coverage: Coverage2;
  demand: SkillDemand[];
  education?: EducationDemand;
  families: FamilyShare[];
  family?: string;
  jobsConsidered: number;
  missing: Upskill[];
  nextMoves: NextMove[];
  ownFamily?: string;
  quickWins: QuickWin[];
  rescoreJobs: number;
  scoreAllowance?: number;
  summary?: string;
  version: string;
  windowDays: number;
  withNearMisses?: NearMissView;
}
/**
 * Skill asks — one job asking for one skill — by where the CV stands on them. Counted over
 * asks rather than distinct skills, so a skill twenty jobs want weighs twenty times one that a
 * single job mentions.
 *
 * 20 Nov: `covered`, `quick_wins` and `missing` are the asks of jobs on the list, as before; the
 * `near_*` three are the near misses' asks, plain counts too (0 in the view without them). The
 * page draws a near-miss ask as `NearMissView.near_weight` (0.5) of an ask — the weight the gap
 * list gives a near miss — so the donut's shares are (list + 0.5 × near) over the same sum, and
 * its labels say both counts. Coverage is not lifted for poorly matched jobs: it answers "how
 * much of what's asked does the CV show", which an inflated gap would misstate.
 */
export interface Coverage2 {
  covered: number;
  missing: number;
  nearCovered: number;
  nearMissing: number;
  nearQuickWins: number;
  quickWins: number;
}
export interface UpskillsVersion {
  version: string;
}
/**
 * One CV line the Writing card has a suggestion for. `source_id` is the master-CV line it
 * shows, so "add a figure" can point at the line to edit.
 */
export interface WritingBullet {
  figurePrompt?: string;
  issues: ("weak_verb" | "no_verb" | "no_number")[];
  sourceId: string | null;
  suggestions: string[];
  text: string;
  weakPhrase?: string;
  where: string;
}
/**
 * ATSC-09 (20 Nov): how the CV reads, from the JobLeads review of 19 Nov. Suggestions only:
 * it changes no line, invents no number, and is not part of the ATS score.
 */
export interface WritingReport {
  actionShare: number;
  bulletCount: number;
  bullets: WritingBullet[];
  numberShare: number;
  skills: WritingTarget;
  summary: WritingTarget;
}
