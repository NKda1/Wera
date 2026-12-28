"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState, type DragEvent } from "react";
import { STATUS_LABEL } from "@/lib/applications";
import { api, type ReasonCode } from "@/lib/api";
import { formatDate, formatTime } from "@/lib/format";
import type { ApplicationListItem, ApplicationStatus } from "@/lib/types";
import { cn } from "@/lib/ui/cn";
import { useToast } from "@/lib/ui/Toast";
import { usePoll } from "@/lib/poll";
import { CLOSED, COLUMNS, dropOn, dueThisWeek, relDay, type DropZone, type Sort } from "./board";
import type { Ask } from "./MoveDialogs";
import { TrackerCard, type CardActions } from "./TrackerCard";
import { TrackerList } from "./TrackerList";
import dynamic from "next/dynamic";

// 4 Dec (M4): the move dialogs (and the reason dialog inside them) open only when a move needs a
// word from you, so they load then, as the shortlist's dialogs do.
const MoveDialogs = dynamic(() => import("./MoveDialogs").then((m) => m.MoveDialogs));

const DRAG_TYPE = "text/x-wera-application";
const VIEW_KEY = "wera.tracker.view";
const SORT_KEY = "wera.tracker.sort";
/** A long column shows this many cards, then "Show all". */
const CAP = 12;

type View = "board" | "list";

function readPref<T>(key: string, fallback: T, ok: (v: unknown) => boolean): T {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return fallback;
    const v = JSON.parse(raw);
    return ok(v) ? (v as T) : fallback;
  } catch {
    return fallback;
  }
}
function writePref(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // A private window or blocked storage: the choice lasts until the page is left.
  }
}

/** The tracker (TRK-01/02/04, 23 Nov): a board that fits the page, or a sortable list, with the
 *  week's follow-ups and interviews above it. Cards move by drag or by their "Move to…" menu; both
 *  follow §7.2 (`board.ts`), and a move that needs a date or a reason asks for it first. */
export function TrackerBoard({ apps: served }: { apps: ApplicationListItem[] }) {
  const router = useRouter();
  const toast = useToast();
  const [ask, setAsk] = useState<Ask>();
  const [view, setView] = useState<View>("board");
  const [sort, setSort] = useState<Sort>({ key: "status", dir: "asc" });
  const [dragging, setDragging] = useState<ApplicationListItem>();
  const [over, setOver] = useState<DropZone>();
  // What a move returned, shown until the refreshed list arrives (and dropped when it does).
  const [moved, setMoved] = useState<{ for: ApplicationListItem[]; map: Record<string, ApplicationListItem> }>({ for: served, map: {} });
  const overrides = moved.for === served ? moved.map : {};
  const apps = served.map((a) => overrides[a.id] ?? a).filter((a) => a.status !== "discarded");

  useEffect(() => {
    setView(readPref<View>(VIEW_KEY, "board", (v) => v === "board" || v === "list"));
    setSort(readPref<Sort>(SORT_KEY, { key: "status", dir: "asc" }, (v) => !!v && typeof v === "object" && "key" in v && "dir" in v));
  }, []);

  // A draft lands on the server: poll the list, one call at a time and not while the tab is hidden,
  // and refresh the page only once a draft has finished (4 Dec). A whole-page refresh every 2 s took
  // ~7 s each, and the next replaced it before it finished, so a finished draft never showed.
  const drafting = apps.some((a) => a.status === "drafting");
  usePoll(
    async () => {
      const now = new Map((await api.listApplications()).items.map((a) => [a.id, a.status]));
      if (apps.some((a) => a.status === "drafting" && now.get(a.id) !== "drafting")) router.refresh();
    },
    2000,
    drafting,
  );

  const settle = (app: ApplicationListItem, next: Partial<ApplicationListItem>) => {
    setMoved((m) => ({ for: served, map: { ...(m.for === served ? m.map : {}), [app.id]: { ...app, ...next } } }));
    router.refresh();
  };
  const fail = (err: unknown, fallback: string) => toast({ tone: "error", message: err instanceof Error ? err.message : fallback });

  const patch: CardActions["patch"] = async (app, body, message) => {
    try {
      settle(app, await api.patchApplication(app.id, body));
      toast({ tone: "ok", message });
      return true;
    } catch (err) {
      fail(err, "Couldn't save.");
      return false;
    }
  };

  const doMove = async (app: ApplicationListItem, to: ApplicationStatus, extra: { submittedAt?: string; interviewAt?: string; reasonCode?: ReasonCode; reason?: string } = {}) => {
    try {
      const out = await api.patchApplication(app.id, { status: to, ...extra });
      settle(app, out);
      const message =
        to === "submitted"
          ? `${app.job.company}: marked submitted. Follow-up on ${formatDate(out.followUpAt, { weekday: "short", day: "numeric", month: "short" })}.`
          : to === "discarded"
            ? app.status === "drafting"
              ? "Draft cancelled. The job is back on your shortlist."
              : "Pack discarded."
            : `${app.job.company} moved to ${STATUS_LABEL[to].toLowerCase()}.`;
      toast({ tone: "ok", message });
    } catch (err) {
      fail(err, "Couldn't move it.");
    }
  };

  const approve = async (app: ApplicationListItem) => {
    try {
      settle(app, await api.approvePack(app.id));
      toast({ tone: "ok", message: `${app.job.company}: pack approved. Apply on the employer's site, then mark it submitted.` });
    } catch (err) {
      fail(err, "Couldn't approve it.");
    }
  };

  /** Every move starts here, from a drop or a menu: the ones that need a say ask first. */
  const move: CardActions["move"] = (app, to) => {
    if (to === "approved") setAsk({ step: "approve", app });
    else if (to === "submitted") setAsk({ step: "submit", app });
    else if (to === "interview") setAsk({ step: "interview", app });
    else if (to === "rejected" || to === "withdrawn") setAsk({ step: "close", app, options: [to] });
    else if (to === "discarded") setAsk({ step: "discard", app });
    else doMove(app, to);
  };
  const actions: CardActions = { move, patch };

  // ---- drag and drop (native; the Move menu is the keyboard path) ----
  const startDrag = (app: ApplicationListItem) => (e: DragEvent<HTMLLIElement>) => {
    e.dataTransfer.setData(DRAG_TYPE, app.id);
    e.dataTransfer.effectAllowed = "move";
    setDragging(app);
  };
  const endDrag = () => {
    setDragging(undefined);
    setOver(undefined);
  };
  const zoneProps = (zone: DropZone) => ({
    onDragOver: (e: DragEvent) => {
      if (!dragging && !e.dataTransfer.types.includes(DRAG_TYPE)) return;
      // Accepted everywhere, so an illegal drop still lands and can say why it snapped back.
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      if (over !== zone) setOver(zone);
    },
    onDragLeave: (e: DragEvent) => {
      if (!(e.currentTarget as HTMLElement).contains(e.relatedTarget as Node | null) && over === zone) setOver(undefined);
    },
    onDrop: (e: DragEvent) => {
      e.preventDefault();
      const id = e.dataTransfer.getData(DRAG_TYPE);
      const app = apps.find((a) => a.id === id) ?? dragging;
      endDrag();
      if (!app) return;
      const d = dropOn(app.status, zone);
      if (d.kind === "illegal") toast({ tone: "attention", message: `${app.job.company} stays where it was. ${d.reason}` });
      else if (d.kind === "move") move(app, d.to);
      else if (d.kind === "close") setAsk({ step: "close", app, options: d.options });
    },
  });
  /** How a zone looks while a card is dragged: open to it, or not. */
  const zoneTone = (zone: DropZone) => {
    if (!dragging) return "";
    const d = dropOn(dragging.status, zone);
    if (d.kind === "same") return "";
    if (d.kind === "illegal") return "opacity-50";
    return over === zone ? "outline-2 outline-dashed outline-forest-700 bg-mint-100" : "outline-1 outline-dashed outline-forest-700/60";
  };

  const now = Date.now();
  const due = dueThisWeek(apps, now);
  const overdue = due.filter((d) => d.overdue).length;
  const count = (s: ApplicationStatus) => apps.filter((a) => a.status === s).length;
  const closed = apps.filter((a) => CLOSED.includes(a.status));

  const reveal = (id: string) => {
    const el = document.getElementById(view === "list" ? `row-${id}` : `card-${id}`);
    if (!el) return;
    el.closest("details")?.setAttribute("open", "");
    el.scrollIntoView({ behavior: "smooth", block: "center" });
    el.focus({ preventScroll: true });
  };

  return (
    <div>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <h1 className="text-[34px] leading-[1.05] font-bold tracking-[-0.025em] sm:text-display">Tracker</h1>
          <p className="mt-2 text-small text-ink-2">
            {count("ready_for_review")} to review · {count("submitted")} submitted · {count("interview")} interviewing · {count("offer")} offers
            {overdue ? (
              <span className="font-semibold text-amber-700">
                {" "}
                · {overdue} follow-up{overdue > 1 ? "s" : ""} overdue
              </span>
            ) : null}
            . Drag a card to move it, or use its Move to… menu. You move every card; WERA never submits anything.
          </p>
        </div>
        <div role="group" aria-label="View" className="flex shrink-0 border-2 border-edge bg-surface p-0.5">
          {(["board", "list"] as const).map((v) => (
            <button
              key={v}
              type="button"
              aria-pressed={view === v}
              onClick={() => {
                setView(v);
                writePref(VIEW_KEY, v);
              }}
              className={cn(
                "min-h-9 px-3.5 text-[14px] font-semibold transition-colors pointer-coarse:min-h-11",
                view === v ? "bg-accent-strong text-white" : "text-ink-2 hover:text-ink",
              )}
            >
              {v === "board" ? "Board" : "List"}
            </button>
          ))}
        </div>
      </div>

      <section aria-labelledby="due-week" className="mt-5 border-2 border-edge bg-surface px-4 py-3">
        <h2 id="due-week" className="text-[14px] font-bold">
          Due this week
        </h2>
        {due.length ? (
          <ul className="mt-2 flex flex-wrap gap-2">
            {due.map((d) => (
              <li key={`${d.app.id}-${d.kind}`}>
                <button
                  type="button"
                  onClick={() => reveal(d.app.id)}
                  className={cn(
                    "flex min-h-9 items-center gap-2 border px-2.5 py-1 text-left text-[13px] hover:border-forest-700 pointer-coarse:min-h-11",
                    d.overdue ? "border-amber-100 bg-amber-50 text-amber-700" : "border-line bg-mint-50",
                  )}
                >
                  <span className="font-semibold">{d.kind === "interview" ? "Interview" : d.overdue ? "Follow-up overdue" : "Follow up"}</span>
                  <span>
                    {d.app.job.company} · {formatDate(d.at, { weekday: "short", day: "numeric", month: "short" })}
                    {d.kind === "interview" ? `, ${formatTime(d.at)}` : ""}
                  </span>
                  {/* 15 Dec (M46): full colour; at 75% opacity it failed contrast on the amber chip (axe). */}
                  <span>{relDay(d.days)}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-1 text-small text-ink-2">Nothing due in the next 7 days. Follow-ups and interviews you set show here.</p>
        )}
      </section>

      {view === "list" ? (
        <TrackerList
          apps={apps}
          actions={actions}
          sort={sort}
          onSort={(s) => {
            setSort(s);
            writePref(SORT_KEY, s);
          }}
        />
      ) : (
        <>
          {/* Fits the page: stacked lanes below xl, side by side from it, where a busy column takes
              more of the width and an empty one is a slim drop target. Cards flow into as many
              sub-columns as their column has room for (container queries). */}
          <div className="mt-4 flex flex-col gap-3 xl:flex-row xl:items-start">
            {COLUMNS.map((col) => {
              const items = apps.filter((a) => col.statuses.includes(a.status));
              return (
                <Column
                  key={col.id}
                  id={col.id}
                  title={col.title}
                  items={items}
                  tone={zoneTone(col.id)}
                  zone={zoneProps(col.id)}
                  actions={actions}
                  dragging={dragging}
                  startDrag={startDrag}
                  endDrag={endDrag}
                />
              );
            })}
          </div>

          <details className={cn("group mt-3 border-2 border-edge bg-mint-100/60", zoneTone("closed"))} {...zoneProps("closed")}>
            <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between px-4 text-[14px] font-bold">
              <span id="col-closed">
                Closed <span className="font-normal text-ink-2">· rejected and withdrawn</span>
              </span>
              <span className="flex items-center gap-2">
                <span className="bg-surface px-2 py-0.5 text-[12px] tabular-nums text-ink-2">{closed.length}</span>
                <span aria-hidden="true" className="text-ink-2 transition-transform group-open:rotate-180">
                  ▾
                </span>
              </span>
            </summary>
            <section aria-labelledby="col-closed" className="@container px-3 pb-3">
              {closed.length ? (
                <ul className="grid gap-2 @md:grid-cols-2 @2xl:grid-cols-3 @4xl:grid-cols-4">
                  {closed.map((a) => (
                    <TrackerCard key={a.id} app={a} actions={actions} dragging={dragging?.id === a.id} onDragStart={startDrag(a)} onDragEnd={endDrag} />
                  ))}
                </ul>
              ) : (
                <p className="px-1 text-small text-ink-2">Nothing closed. Drop a card here when you hear no, or withdraw.</p>
              )}
            </section>
          </details>
        </>
      )}

      {ask ? <MoveDialogs ask={ask} onClose={() => setAsk(undefined)} onApprove={approve} onMove={doMove} /> : null}
    </div>
  );
}

function Column({
  id,
  title,
  items,
  tone,
  zone,
  actions,
  dragging,
  startDrag,
  endDrag,
}: {
  id: string;
  title: string;
  items: ApplicationListItem[];
  tone: string;
  zone: Record<string, (e: DragEvent) => void>;
  actions: CardActions;
  dragging: ApplicationListItem | undefined;
  startDrag: (app: ApplicationListItem) => (e: DragEvent<HTMLLIElement>) => void;
  endDrag: () => void;
}) {
  const [all, setAll] = useState(false);
  const empty = !items.length;
  const shown = all ? items : items.slice(0, CAP);
  return (
    <section
      data-column={id}
      aria-labelledby={`col-${id}`}
      {...zone}
      // A busy column takes up to three shares of the width; an empty one stays slim.
      style={empty ? undefined : { flexGrow: Math.min(items.length, 3) }}
      className={cn(
        "@container border-2 border-edge bg-mint-100/60 transition-[background-color,opacity] duration-150",
        empty ? "flex items-center justify-between px-4 py-2 xl:w-36 xl:shrink-0 xl:flex-col xl:items-stretch xl:justify-start xl:px-3 xl:py-3" : "p-3 xl:min-w-44 xl:basis-0",
        tone,
      )}
    >
      <h2 id={`col-${id}`} className={cn("flex items-center justify-between gap-2 px-1 text-[14px] font-bold", !empty && "mb-3")}>
        {title}
        <span className="bg-surface px-2 py-0.5 text-[12px] tabular-nums text-ink-2">{items.length}</span>
      </h2>
      {empty ? (
        <p className="text-[12px] text-ink-2 xl:mt-3 xl:border xl:border-dashed xl:border-line xl:px-2 xl:py-6 xl:text-center">{dragging ? "Drop here" : "Nothing here"}</p>
      ) : (
        <>
          <ul className="grid gap-2 @md:grid-cols-2 @2xl:grid-cols-3 @4xl:grid-cols-4">
            {shown.map((a) => (
              <TrackerCard key={a.id} app={a} actions={actions} dragging={dragging?.id === a.id} onDragStart={startDrag(a)} onDragEnd={endDrag} />
            ))}
          </ul>
          {items.length > CAP ? (
            <button type="button" onClick={() => setAll(!all)} className="mt-2 min-h-9 px-1 text-[13px] font-semibold text-forest-700 underline underline-offset-2">
              {all ? "Show fewer" : `Show all ${items.length}`}
            </button>
          ) : null}
        </>
      )}
    </section>
  );
}
