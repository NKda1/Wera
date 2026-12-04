"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { coverageLabel } from "@/lib/atsCoverage";
import { employerLine, formatAgo, formatLocation, locationTitle } from "@/lib/format";
import { APPLICATION_SORTS, isApplicationSortKey, sortApplications, type ApplicationSortKey } from "@/lib/sorting";
import type { ApplicationListItem } from "@/lib/types";
import { Button, ButtonLink } from "@/lib/ui/Button";
import { Card } from "@/lib/ui/Card";
import { Pill } from "@/lib/ui/Pill";
import { ScoreRing } from "@/lib/ui/ScoreRing";
import { SortSwitch } from "@/lib/ui/SortSwitch";
import { useToast } from "@/lib/ui/Toast";
import { DraftProgress } from "./DraftProgress";
import { JobLinks } from "@/lib/ui/JobLinks";
import { usePoll } from "@/lib/poll";

type Item = ApplicationListItem;

// The statuses this screen lists (`review/page.tsx` filters the same way).
const SHOWN = ["drafting", "changes_requested", "ready_for_review", "approved"];
const SORT_KEY = "wera.review.sort";

export function ReviewList({ apps: served }: { apps: Item[] }) {
  const router = useRouter();
  const toast = useToast();
  const [cancelling, setCancelling] = useState<string>();
  // The list as last polled, until the server sends a newer one (and dropped when it does).
  const [polled, setPolled] = useState<{ for: Item[]; items: Item[] }>({ for: served, items: served });
  const apps = polled.for === served ? polled.items : served;
  const drafting = apps.filter((a) => a.status === "drafting" || a.status === "changes_requested");
  // 4 Dec (M14): the packs waiting and the approved ones in the order the person picked — best
  // match, ATS coverage, newest or company — remembered on this device (read after mount, so the
  // first paint matches the server's). Drafting keeps its own order: those are still moving.
  const [sort, setSortState] = useState<ApplicationSortKey>("match");
  useEffect(() => {
    try {
      const saved = localStorage.getItem(SORT_KEY);
      if (isApplicationSortKey(saved)) setSortState(saved);
    } catch {
      // Blocked storage: best match.
    }
  }, []);
  const setSort = (v: ApplicationSortKey) => {
    setSortState(v);
    try {
      localStorage.setItem(SORT_KEY, v);
    } catch {
      // A private window or blocked storage: the choice lasts until the page is left.
    }
  };
  const ready = sortApplications(apps.filter((a) => a.status === "ready_for_review"), sort);
  const approved = sortApplications(apps.filter((a) => a.status === "approved"), sort);

  // Drafts advance on the server; poll the list until they land (4 Dec). It was a whole-page refresh
  // every 2 s: each took ~7 s, the next replaced it before it finished, and a draft done in 20 s sat
  // "halfway" for minutes while the renders piled up on the agent. Now the list alone, one call at a
  // time and not while the tab is hidden; the page is refreshed only when a status changes, for the
  // nav badge and everything else the server drew.
  usePoll(
    async () => {
      const items = (await api.listApplications()).items.filter((a) => SHOWN.includes(a.status));
      const before = new Map(apps.map((a) => [a.id, a.status]));
      setPolled({ for: served, items });
      if (items.length !== apps.length || items.some((a) => before.get(a.id) !== a.status)) router.refresh();
    },
    2000,
    // A failed draft parked as `changes_requested` waits for the person; only a running one moves.
    apps.some((a) => a.status === "drafting"),
  );

  return (
    <div className="mx-auto max-w-[920px]">
      {ready.length ? <Pill tone="amber">Gate 2 · {ready.length === 1 ? "1 pack needs" : `${ready.length} packs need`} your approval</Pill> : <Pill tone="green">Gate 2 · nothing waiting</Pill>}
      <h1 className="mt-3 text-[34px] leading-[1.05] font-bold tracking-[-0.025em] sm:text-display">Review</h1>
      <p className="mt-2 text-small text-ink-2">Every pack is built only from your master CV. Read it, edit anything, then approve it before you use it.</p>

      {drafting.length ? (
        <Section title="Drafting">
          {drafting.map((a) => (
            <Card key={a.id} className="flex flex-wrap items-center justify-between gap-4 p-5">
              <div className="min-w-0 flex-1 basis-64">
                <h3 className="text-h2">{a.job.title}</h3>
                <p className="text-small text-ink-2">
                  {employerLine(a.job)} · <span title={locationTitle(a.job)}>{formatLocation(a.job)}</span>
                  {a.changeNote ? ` · redrafting with your note` : ""}
                </p>
                <div className="mt-3">{a.draft ? <DraftProgress step={a.draft.step} progress={a.draft.progress} /> : null}</div>
              </div>
              <Button
                variant="secondary"
                busy={cancelling === a.id}
                onClick={async () => {
                  setCancelling(a.id);
                  try {
                    await api.patchApplication(a.id, { status: "discarded" });
                    toast({ tone: "ok", message: `Cancelled. ${a.job.title} is back on your shortlist.` });
                    router.refresh();
                  } catch (err) {
                    toast({ tone: "error", message: err instanceof Error ? err.message : "Couldn't cancel." });
                  } finally {
                    setCancelling(undefined);
                  }
                }}
              >
                Cancel
              </Button>
            </Card>
          ))}
        </Section>
      ) : null}

      <Section
        title="Needs your approval"
        aside={ready.length + approved.length > 1 ? <SortSwitch label="Sort packs" value={sort} options={APPLICATION_SORTS} onChange={setSort} /> : null}
      >
        {ready.map((a) => (
          <PackRow key={a.id} app={a} primary />
        ))}
        {!ready.length ? (
          <Card className="px-6 py-10 text-center">
            <p className="text-h2">Nothing to review</p>
            <p className="mx-auto mt-2 max-w-md text-ink-2">Approve a job on your shortlist and WERA drafts a tailored CV, cover letter and ATS report for it.</p>
            <ButtonLink href="/jobs" className="mt-5">
              Go to the shortlist
            </ButtonLink>
          </Card>
        ) : null}
      </Section>

      {approved.length ? (
        <Section title="Approved · ready to send">
          {approved.map((a) => (
            <PackRow key={a.id} app={a} />
          ))}
        </Section>
      ) : null}
    </div>
  );
}

function Section({ title, aside, children }: { title: string; aside?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section className="mt-8">
      {/* 4 Dec (M14): the sort switch sits beside the first sorted section's heading, and wraps under it on a phone. */}
      <div className="mb-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <h2 className="text-[13px] font-bold tracking-[0.08em] text-forest-700 uppercase">{title}</h2>
        {aside}
      </div>
      <div className="flex flex-col gap-3">{children}</div>
    </section>
  );
}

function PackRow({ app, primary }: { app: Item; primary?: boolean }) {
  // When drafting began. Phase 1 added a fixed 6s to guess when it finished; the graph
  // takes as long as the models take, so the honest figure is the one that is stored.
  const draftedAt = app.draftStartedAt ?? app.createdAt;
  return (
    <Card className="flex flex-wrap items-center gap-4 p-5">
      <ScoreRing score={app.job.fitTotal} size="sm" />
      <div className="min-w-0 flex-1">
        <h3 className="text-h2">
          <Link href={`/review/${app.id}`} className="hover:text-forest-700">
            {app.job.title}
          </Link>
        </h3>
        <p className="text-small text-ink-2">
          {employerLine(app.job)} · <span title={locationTitle(app.job)}>{formatLocation(app.job)}</span> · {app.status === "approved" ? `approved ${formatAgo(app.approvedAt)}` : `drafted ${formatAgo(draftedAt)}`}
          <AtsLabel app={app} />
        </p>
        <JobLinks job={app.job} className="mt-1" />
      </div>
      {/* Its own row on a phone: beside the text, the title and meta got ~100px and broke into
          five lines, because a `flex-1` text column never lets the row wrap. */}
      <ButtonLink href={`/review/${app.id}`} variant={primary ? "primary" : "secondary"} className="basis-full sm:basis-auto">
        {primary ? "Review pack" : "Open pack"}
      </ButtonLink>
    </Card>
  );
}

/** " · ATS 40%", or " · ATS not measured" with the report's reason when the post named no keywords (3 Dec). */
function AtsLabel({ app }: { app: Item }) {
  const label = coverageLabel(app.coverage, app.coverageUnmeasured);
  if (!label) return null;
  return label.title ? (
    <span title={label.title}>{` · ATS ${label.text.toLowerCase()}`}</span>
  ) : (
    <>{` · ATS ${label.text}`}</>
  );
}
