"use client";

import { Download, Eye, EyeOff, Lock, Upload } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, ApiRequestError } from "@/lib/api";
import { rescoreNote } from "@/lib/upskills";
import { withFound } from "@/lib/contactFound";
import type { Contact, ContactProposal, CvInsights, CvIssue, MasterCV } from "@/lib/types";
import { Button } from "@/lib/ui/Button";
import { Chip } from "@/lib/ui/Chip";
import { ContactFound } from "@/lib/ui/ContactFound";
import { Dialog } from "@/lib/ui/Dialog";
import { FieldError, Input, Label, Textarea } from "@/lib/ui/Field";
import { Pill } from "@/lib/ui/Pill";
import { useToast } from "@/lib/ui/Toast";
import { cn } from "@/lib/ui/cn";
import { digest, dirtySections, fieldId, SECTIONS, sectionOf, type SectionId, skillsChanged, valueAt } from "./_lib/editor";
import { AddButton, DateField, IconButton } from "./_components/fields";
import { PreviewPane, usePreview } from "./_components/PreviewPane";
import { Readiness } from "./_components/Readiness";
import { RolesSection } from "./_components/RolesSection";
import { Section } from "./_components/Section";
import { SideMenu } from "./_components/SideMenu";
import { SkillsEditor } from "./_components/SkillsEditor";
import { StrengthCard } from "./_components/StrengthCard";
import { MasterLetterCard } from "./_components/MasterLetterCard";
import dynamic from "next/dynamic";

// 4 Dec (M4): opened on a click, so loaded on one — and it brings the YAML parser with it, which the
// editor itself needs only to export (loaded then, below).
const ImportCvDialog = dynamic(() => import("./_components/ImportCvDialog").then((m) => m.ImportCvDialog));

const pad = (n: number) => String(n).padStart(2, "0");

// Per viewer, in this browser only: which sections are open and whether the preview pane shows.
const OPEN_KEY = "wera.cv.open";
const PREVIEW_KEY = "wera.cv.preview";
const DEFAULT_OPEN: SectionId[] = ["experience"];

function remembered<T>(key: string, fallback: T): T {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}
function remember(key: string, value: unknown) {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Private windows and blocked storage: the page works without it.
  }
}

/**
 * The Master CV (CV-04, revised 23 Nov as CV-10…12): collapsible sections with a sticky menu, a live
 * preview rendered by RenderCV beside the form, how each line and skill performs against the recent
 * jobs, and the skills as chips with Upskills' suggestions. One save for everything, which never
 * deletes anything (CV-08).
 */
export function CvEditor({
  initialCv,
  initialContact,
}: {
  initialCv: MasterCV;
  initialContact: Contact;
}) {
  const router = useRouter();
  const toast = useToast();
  const [saved, setSaved] = useState(initialCv);
  const [savedContact, setSavedContact] = useState(initialContact);
  const [cv, setCv] = useState(initialCv);
  const [contact, setContact] = useState(initialContact);
  const [errors, setErrors] = useState<Record<string, string>>({});
  // 4 Dec: the CV as it was when the save was refused, so an error goes once its field changes.
  // A month typed into a refused start kept "Add the month this started" under it until the next
  // save, which read as the month not being taken.
  const [refused, setRefused] = useState<MasterCV | null>(null);
  const [saving, setSaving] = useState(false);
  const [importing, setImporting] = useState(false);
  const [imported, setImported] = useState(false);
  // 6 Dec: the contact details read off the imported CV, and whether to keep them. Kept, they are
  // the editor's contact, so the save puts them after the CV like any edited contact field.
  const [found, setFound] = useState<ContactProposal>();
  const [useFound, setUseFound] = useState(true);
  // A new CV from an import asks what happens to the jobs first (18 Nov); an edit never does.
  const [choosing, setChoosing] = useState(false);
  const [profileStale, setProfileStale] = useState(false);
  const [open, setOpen] = useState<Set<SectionId>>(() => new Set(DEFAULT_OPEN));
  const [showPreview, setShowPreview] = useState(true);
  const [insights, setInsights] = useState<CvInsights | null>(null);
  const [insightsError, setInsightsError] = useState<string>();

  // After hydration, so the server's render and the first client render agree.
  useEffect(() => {
    setOpen(new Set(remembered<SectionId[]>(OPEN_KEY, DEFAULT_OPEN)));
    setShowPreview(remembered<boolean>(PREVIEW_KEY, true));
  }, []);

  const loadInsights = useCallback(() => {
    api.getCvInsights().then(
      (x) => {
        setInsights(x);
        setInsightsError(undefined);
      },
      (e: unknown) => setInsightsError(e instanceof Error ? e.message : "Couldn't load them."),
    );
  }, []);
  useEffect(loadInsights, [loadInsights]);

  const preview = usePreview(cv, showPreview);

  const cvDirty = JSON.stringify(cv) !== JSON.stringify(saved);
  const contactDirty = JSON.stringify(contact) !== JSON.stringify(savedContact);
  const dirty = cvDirty || contactDirty;
  const dirtyAt = dirtySections(cv, saved, contact, savedContact);

  const edit = (fn: (d: MasterCV) => void) =>
    setCv((d) => {
      const n = structuredClone(d);
      fn(n);
      return n;
    });
  const err = (path: string) => (errors[path] && valueAt(cv, path) === valueAt(refused, path) ? errors[path] : undefined);

  const setOpenSections = (next: Set<SectionId>) => {
    setOpen(next);
    remember(OPEN_KEY, [...next]);
  };
  const toggle = (id: SectionId) => {
    const next = new Set(open);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setOpenSections(next);
  };
  const go = (id: SectionId, focus?: string) => {
    if (!open.has(id)) setOpenSections(new Set([...open, id]));
    // After the section has opened, so the field exists and is visible.
    requestAnimationFrame(() => {
      const el = focus ? document.getElementById(focus) : null;
      (el ?? document.getElementById(`sec-${id}`))?.scrollIntoView({ behavior: "smooth", block: el ? "center" : "start" });
      el?.focus({ preventScroll: true });
    });
  };
  const goToIssue = (issue: CvIssue) => issue.where && go(sectionOf(issue.where), fieldId(issue.where));

  const roles = [...cv.experience, ...cv.projects];
  const untagged = roles.flatMap((r) => r.bullets.filter((b) => b.tags.length === 0).map((b) => b.id));
  const skillsMoved = skillsChanged(cv, saved);

  const save = async () => {
    // A new CV asks what to do with the jobs: keep and re-score them, or start fresh. 4 Dec: always
    // offered on an import, since starting fresh clears only this account's own jobs.
    if (imported && cvDirty) return setChoosing(true);
    await persist();
  };

  /** `fresh` only for an imported CV: keep the jobs and re-score them, or start over. */
  const persist = async (fresh?: boolean) => {
    setChoosing(false);
    setSaving(true);
    setErrors({});
    try {
      let cleared = 0;
      if (cvDirty) {
        const { version, clearedJobs } = await api.putCv(cv, imported ? { replace: true, fresh: fresh ?? false } : {});
        const next = { ...cv, version };
        setCv(next);
        setSaved(next);
        cleared = clearedJobs;
      }
      if (contactDirty) {
        const c = await api.putContact(contact);
        setContact(c);
        setSavedContact(c);
      }
      setImported(false);
      setFound(undefined);
      // PRF-04: a new CV is how someone changes the kind of job they're looking for, but the
      // search profile is what the intake run actually uses.
      setProfileStale(cvDirty);
      // `clearedJobs` is non-zero only when the person chose to start fresh with an imported CV;
      // naming the number is the point, since a shortlist that empties itself reads as a bug.
      const savedMsg = `Saved as version ${saved.version + 1}.`;
      toast({
        tone: "ok",
        message: !cvDirty
          ? "Contact details saved."
          : cleared
            ? `${savedMsg} Cleared ${cleared} job${cleared === 1 ? "" : "s"} and everything built from them — run a search to start fresh.`
            : savedMsg,
      });
      if (cvDirty) loadInsights();
      router.refresh();
    } catch (e) {
      if (e instanceof ApiRequestError && e.fields) {
        setErrors(e.fields);
        setRefused(cv);
        const where = Object.keys(e.fields).map(sectionOf);
        setOpenSections(new Set([...open, ...where]));
      }
      toast({ tone: "error", message: e instanceof Error ? e.message : "Couldn't save." });
    } finally {
      setSaving(false);
    }
  };

  const exportYaml = async () => {
    const { default: YAML } = await import("yaml");
    const blob = new Blob([YAML.stringify(saved)], { type: "application/yaml" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `master-cv-v${saved.version}.yaml`;
    a.click();
    URL.revokeObjectURL(a.href);
  };

  const sectionProps = (id: SectionId) => ({
    id,
    title: SECTIONS.find((s) => s.id === id)!.label,
    digest: digest(id, cv, contact),
    open: open.has(id),
    dirty: dirtyAt.has(id),
    onToggle: () => toggle(id),
  });
  const summaryCheck = preview.summary ?? insights?.readiness.summary;

  return (
    <div className="mx-auto max-w-[1440px]">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <Pill tone="green" dot={false}>
            Version {saved.version}
          </Pill>
          <h1 className="mt-3 text-[34px] leading-[1.05] font-bold tracking-[-0.025em] sm:text-display">Master CV</h1>
          <p className="mt-2 max-w-xl text-small text-ink-2">
            The single source of truth for every search and every pack. Tailored lines must cite a line here, and each line keeps its id forever.
          </p>
        </div>
        <Button
          variant="secondary"
          aria-pressed={showPreview}
          onClick={() => {
            setShowPreview(!showPreview);
            remember(PREVIEW_KEY, !showPreview);
          }}
        >
          {showPreview ? <EyeOff className="size-4" aria-hidden="true" /> : <Eye className="size-4" aria-hidden="true" />}
          {showPreview ? "Hide preview" : "Show preview"}
        </Button>
      </header>

      {/* 4 Dec (M9): the CV reviewed against every scored job; its Add and "I have this" (M11) write
          into this draft, so they are saved with everything else. */}
      <StrengthCard version={saved.version} draft={cv} onDraft={setCv} />

      <Readiness insights={insights} failed={insightsError} />

      {imported ? (
        <p className="mt-5 rounded-control bg-mint-100 px-4 py-3 text-[14px] text-forest-900" role="status">
          Imported. Nothing is saved yet: check every section — especially dates — then save it as version {saved.version + 1}.
        </p>
      ) : null}
      {imported && found ? (
        <div className="mt-3 rounded-control border border-line bg-surface px-4 py-3">
          <ContactFound
            found={found}
            use={useFound}
            onUse={(use) => {
              setUseFound(use);
              setContact(use ? withFound(savedContact, found) : savedContact);
            }}
          />
        </div>
      ) : null}

      {profileStale ? (
        <div className="mt-5 rounded-control border border-amber-100 bg-amber-50 px-4 py-3 text-[14px] text-amber-700" role="status">
          <p className="font-semibold">Your search profile still comes from the old CV</p>
          <p className="mt-1">
            Searches use the profile, not the CV directly, so nothing has changed about what WERA looks for yet.{" "}
            <Link href="/jobs" className="font-semibold underline underline-offset-2">
              Regenerate it from this CV
            </Link>{" "}
            — you see what would change and choose what to keep.
          </p>
        </div>
      ) : null}

      {untagged.length || cv.skills.length === 0 ? (
        <div className="mt-5 rounded-control border border-amber-100 bg-amber-50 px-4 py-3 text-[14px] text-amber-700" role="status">
          <p className="font-semibold">Matching works better with a little more detail</p>
          <ul className="mt-1 list-disc pl-5">
            {untagged.length ? (
              <li>
                {untagged.length === 1 ? "1 line has" : `${untagged.length} lines have`} no tags: {untagged.join(", ")}.
              </li>
            ) : null}
            {cv.skills.length === 0 ? <li>Your CV has no skills list, so keyword coverage can&apos;t be checked.</li> : null}
          </ul>
        </div>
      ) : null}

      <div
        className={cn(
          "mt-6 lg:grid lg:items-start lg:gap-8",
          showPreview ? "lg:grid-cols-[150px_minmax(0,1fr)] xl:grid-cols-[150px_minmax(0,1fr)_minmax(300px,0.75fr)]" : "lg:grid-cols-[170px_minmax(0,900px)]",
        )}
      >
        <SideMenu
          open={open}
          dirty={dirtyAt}
          onGo={(id) => go(id)}
          allOpen={open.size === SECTIONS.length}
          onAll={(all) => setOpenSections(new Set(all ? SECTIONS.map((s) => s.id) : []))}
          preview={showPreview}
        />

        {/* `@container`: the form's rows lay out by the width they have, which the preview halves. */}
        <div className="@container mt-4 flex min-w-0 flex-col gap-4 lg:mt-0">
          <Section {...sectionProps("contact")} action={<Lock className="mt-3 size-5 text-forest-700" aria-label="Contact details stay private" />}>
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <Label htmlFor={fieldId("person.name")}>Name</Label>
                <Input id={fieldId("person.name")} value={cv.person.name} onChange={(e) => edit((d) => void (d.person.name = e.target.value))} invalid={!!err("person.name")} />
                <FieldError>{err("person.name")}</FieldError>
              </div>
              <div>
                <Label htmlFor={fieldId("person.location")}>Location</Label>
                <Input id={fieldId("person.location")} value={cv.person.location} onChange={(e) => edit((d) => void (d.person.location = e.target.value))} />
              </div>
              <div className="sm:col-span-2">
                <Label htmlFor={fieldId("person.headline")}>Headline</Label>
                <Input id={fieldId("person.headline")} value={cv.person.headline ?? ""} onChange={(e) => edit((d) => void (d.person.headline = e.target.value))} />
              </div>
            </div>
            <fieldset className="mt-4">
              <legend className="mb-1.5 text-[14px] font-semibold">Links</legend>
              <ul className="space-y-2">
                {cv.person.links.map((l, i) => (
                  // Label and remove on one line, the URL under them at full width on a phone.
                  <li key={i} className="grid grid-cols-[1fr_auto] gap-2 @xl:grid-cols-[minmax(0,140px)_1fr_auto]">
                    <Input aria-label={`Link ${i + 1} label`} value={l.label} onChange={(e) => edit((d) => void (d.person.links[i].label = e.target.value))} placeholder="Portfolio" />
                    <Input
                      aria-label={`Link ${i + 1} URL`}
                      value={l.url}
                      onChange={(e) => edit((d) => void (d.person.links[i].url = e.target.value))}
                      placeholder="https://"
                      className="col-span-2 row-start-2 font-mono text-[13px] @xl:col-span-1 @xl:row-start-auto"
                    />
                    <IconButton label={`Remove link ${l.label || i + 1}`} onClick={() => edit((d) => void d.person.links.splice(i, 1))} />
                  </li>
                ))}
              </ul>
              <AddButton onClick={() => edit((d) => void d.person.links.push({ label: "", url: "" }))}>Add link</AddButton>
            </fieldset>
            <fieldset className="mt-5 border-t border-line pt-4">
              <legend className="sr-only">Contact details</legend>
              <p className="text-[14px] font-semibold">Contact details</p>
              <p className="mt-0.5 text-small text-ink-2">Stored separately and never sent to a model. They&apos;re added to your CV and letter on your machine when you export.</p>
              <div className="mt-3 grid gap-4 @lg:grid-cols-2 @3xl:grid-cols-3">
                <div>
                  <Label htmlFor="c-email">Email</Label>
                  <Input id="c-email" type="email" autoComplete="email" value={contact.email} onChange={(e) => setContact({ ...contact, email: e.target.value })} />
                </div>
                <div>
                  <Label htmlFor="c-phone">Phone</Label>
                  <Input id="c-phone" type="tel" autoComplete="tel" value={contact.phone ?? ""} onChange={(e) => setContact({ ...contact, phone: e.target.value })} />
                </div>
                <div className="@lg:col-span-2 @3xl:col-span-1">
                  <Label htmlFor="c-address">Address</Label>
                  <Input id="c-address" autoComplete="street-address" value={contact.address ?? ""} onChange={(e) => setContact({ ...contact, address: e.target.value })} />
                </div>
              </div>
            </fieldset>
          </Section>

          <Section {...sectionProps("summary")} action={cv.summary ? <Chip variant="source" className="mt-3">{cv.summary.id}</Chip> : null}>
            {/* TAIL-07: a CV that came without a summary gets one WERA wrote from its own lines. Any
                edit makes it theirs: `edit` below replaces the summary without the flag. */}
            {cv.summary?.generated ? <p className="mb-2 text-small text-ink-2">Written by WERA from your CV — edit it to make it yours, or clear it to go without one.</p> : null}
            <Textarea
              aria-label="Summary"
              id={fieldId("summary.text")}
              rows={4}
              value={cv.summary?.text ?? ""}
              onChange={(e) => edit((d) => void (d.summary = { id: d.summary?.id ?? "sum-01", text: e.target.value }))}
            />
            {summaryCheck ? <p className={cn("mt-2 text-small", summaryCheck.ok ? "text-ink-2" : "text-amber-700")}>{summaryCheck.message}</p> : null}
            {cv.summary && insights?.lines[cv.summary.id]?.jobs ? (
              <p className="mt-1 text-small text-ink-2">
                Carries keywords {insights.lines[cv.summary.id].jobs} recent jobs ask for: {insights.lines[cv.summary.id].terms.join(", ")}
                {saved.summary?.text !== cv.summary.text ? " (as last saved)" : ""}
              </p>
            ) : null}
          </Section>

          <Section {...sectionProps("experience")} description="Roles, newest first. Each line shows how it reads and which keywords of recent jobs it carries.">
            <RolesSection kind="experience" cv={cv} saved={saved} edit={edit} err={err} checks={preview.lines} insights={insights} />
          </Section>

          <Section {...sectionProps("projects")} description="Side projects, open source, coursework worth showing.">
            <RolesSection kind="projects" cv={cv} saved={saved} edit={edit} err={err} checks={preview.lines} insights={insights} />
          </Section>

          <Section {...sectionProps("education")}>
            <ul className="space-y-4">
              {cv.education.map((ed, i) => (
                // Five columns only where the month fields get room; two in between.
                <li key={ed.id} className="grid gap-3 @lg:grid-cols-2 @3xl:grid-cols-[1fr_1fr_150px_150px_auto] @3xl:items-end">
                  <div>
                    <Label htmlFor={fieldId(`education.${i}.degree`)}>Degree</Label>
                    <Input id={fieldId(`education.${i}.degree`)} value={ed.degree} onChange={(e) => edit((d) => void (d.education[i].degree = e.target.value))} invalid={!!err(`education.${i}.degree`)} />
                  </div>
                  <div>
                    <Label htmlFor={fieldId(`education.${i}.institution`)}>Institution</Label>
                    <Input
                      id={fieldId(`education.${i}.institution`)}
                      value={ed.institution}
                      onChange={(e) => edit((d) => void (d.education[i].institution = e.target.value))}
                      invalid={!!err(`education.${i}.institution`)}
                    />
                  </div>
                  <DateField
                    id={fieldId(`education.${i}.start`)}
                    label="Start"
                    value={ed.start ?? ""}
                    onChange={(v) => edit((d) => void (d.education[i].start = (v || undefined) as MasterCV["education"][number]["start"]))}
                  />
                  <DateField
                    id={fieldId(`education.${i}.end`)}
                    label="End"
                    value={ed.end ?? ""}
                    onChange={(v) => edit((d) => void (d.education[i].end = (v || undefined) as MasterCV["education"][number]["end"]))}
                  />
                  <span className="justify-self-end @lg:col-span-2 @3xl:col-span-1">
                    <IconButton label={`Remove ${ed.degree || "education"}`} onClick={() => edit((d) => void d.education.splice(i, 1))} />
                  </span>
                </li>
              ))}
            </ul>
            <AddButton onClick={() => edit((d) => void d.education.push({ id: `edu-${pad(d.education.length + 1)}`, degree: "", institution: "" }))}>Add education</AddButton>
          </Section>

          <Section
            {...sectionProps("skills")}
            description="Tailored CVs can only list skills from here. Grouped by how recent jobs file them, with how many ask for each; drag to reorder, open one to edit it."
          >
            <SkillsEditor cv={cv} edit={edit} insights={insights} rescore={skillsMoved && insights ? rescoreNote(insights.rescoreJobs, insights.scoreAllowance) : null} />
          </Section>

          <Section {...sectionProps("import")}>
            <p className="text-small text-ink-2">
              Import a CV as a PDF, DOCX or WERA YAML file; you check everything before it is saved. Export saves version {saved.version} as YAML, without contact details.
            </p>
            <div className="mt-3 flex flex-wrap gap-2">
              <Button variant="secondary" onClick={() => setImporting(true)}>
                <Upload className="size-4" aria-hidden="true" />
                Import
              </Button>
              <Button variant="secondary" onClick={exportYaml} title={`Exports the saved version (v${saved.version}) without contact details`}>
                <Download className="size-4" aria-hidden="true" />
                Export YAML
              </Button>
            </div>
          </Section>

          {/* 6 Dec: the master cover letter. Saved on its own, not with the CV: it isn't part of it. */}
          <MasterLetterCard />

          <div className="sticky bottom-0 z-10 -mx-4 flex flex-wrap items-center justify-end gap-3 border-t border-line bg-mint-50/95 px-4 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] backdrop-blur sm:mx-0 sm:rounded-card sm:border sm:bg-surface/95 sm:px-4">
            <span className="mr-auto text-small text-ink-2">
              {dirty ? (cvDirty ? `Unsaved changes · saves as version ${saved.version + 1}` : "Unsaved contact details") : "All changes saved"}
              {skillsMoved && insights?.rescoreJobs ? ` · re-scores ${insights.rescoreJobs} job${insights.rescoreJobs === 1 ? "" : "s"}` : ""}
            </span>
            {dirty ? (
              <Button
                variant="ghost"
                onClick={() => {
                  setCv(saved);
                  setContact(savedContact);
                  setErrors({});
                  setImported(false);
                  setFound(undefined);
                }}
              >
                Discard
              </Button>
            ) : null}
            <Button onClick={save} busy={saving} disabled={!dirty}>
              Save
            </Button>
          </div>
        </div>

        {showPreview ? (
          <aside className="mt-8 min-w-0 lg:col-start-2 xl:sticky xl:top-6 xl:col-start-auto xl:mt-0 xl:max-h-[calc(100dvh-3rem)] xl:overflow-y-auto">
            <PreviewPane preview={preview} onIssue={goToIssue} />
          </aside>
        ) : null}
      </div>

      {choosing ? (
        <Dialog
          open
          onClose={() => setChoosing(false)}
          title="A new CV: what about your jobs?"
          description="Your scores will be redone against this CV either way. Packs you've already drafted cite lines from the old one."
          footer={
            <>
              <Button variant="ghost" onClick={() => persist(true)}>
                Start fresh
              </Button>
              <Button onClick={() => persist(false)}>Keep my jobs and re-score them</Button>
            </>
          }
        >
          <p className="text-[15px] text-ink-2">
            <strong className="text-ink">Keep my jobs</strong> re-scores the jobs you are applying to first, then offers the rest of the board.{" "}
            <strong className="text-ink">Start fresh</strong> deletes every job, score and pack so the next search starts from nothing.
          </p>
        </Dialog>
      ) : null}

      {importing ? (
        <ImportCvDialog
          onClose={() => setImporting(false)}
          onImported={(proposed) => {
            setCv(proposed.cv);
            setFound(proposed.contact);
            setUseFound(true);
            setContact(withFound(savedContact, proposed.contact));
            setImported(true);
            setImporting(false);
            setOpenSections(new Set(SECTIONS.map((s) => s.id)));
          }}
        />
      ) : null}
    </div>
  );
}

