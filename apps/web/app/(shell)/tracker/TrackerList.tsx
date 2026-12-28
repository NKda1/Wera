"use client";

import Link from "next/link";
import { Fragment, useState } from "react";
import { STATUS_LABEL } from "@/lib/applications";
import { coverageLabel } from "@/lib/atsCoverage";
import type { ApplicationListItem } from "@/lib/types";
import { cn } from "@/lib/ui/cn";
import { firstDir, sortRows, type Sort, type SortKey } from "./board";
import { ActionsMenu, DateText, hasPack, InlineEditor, MoveSelect, type CardActions, type Editing } from "./TrackerCard";

const HEADS: { key: SortKey; label: string; num?: boolean }[] = [
  { key: "company", label: "Company" },
  { key: "role", label: "Role" },
  { key: "fit", label: "Fit", num: true },
  { key: "ats", label: "ATS", num: true },
  { key: "status", label: "Status" },
  { key: "applied", label: "Applied" },
  { key: "followUp", label: "Follow-up" },
  { key: "interview", label: "Interview" },
];

/** The same applications as a table, sorted by any column (TRK-01, 23 Nov). */
export function TrackerList({ apps, actions, sort, onSort }: { apps: ApplicationListItem[]; actions: CardActions; sort: Sort; onSort: (s: Sort) => void }) {
  const rows = sortRows(apps, sort);
  return (
    // Its own sideways scroll on a narrow screen, never the page's; from xl the table fits, so a
    // row's menu isn't clipped by a scroll box.
    <div className="mt-4 overflow-x-auto border-2 border-edge bg-surface xl:overflow-visible">
      <table className="w-full min-w-[860px] border-collapse text-left text-[14px]">
        <caption className="sr-only">Your applications. Press a column heading to sort by it.</caption>
        <thead className="border-b border-line text-[13px] text-ink-2">
          <tr>
            {HEADS.map((h) => {
              const on = sort.key === h.key;
              return (
                <th key={h.key} scope="col" aria-sort={on ? (sort.dir === "asc" ? "ascending" : "descending") : "none"} className={cn("px-3 py-2 font-semibold", h.num && "text-right")}>
                  <button
                    type="button"
                    onClick={() => onSort({ key: h.key, dir: on ? (sort.dir === "asc" ? "desc" : "asc") : firstDir(h.key) })}
                    className={cn("inline-flex min-h-9 items-center gap-1 hover:text-ink", on && "text-ink")}
                  >
                    {h.label}
                    <span aria-hidden="true" className={cn("text-[11px]", !on && "opacity-0")}>
                      {sort.dir === "asc" ? "▲" : "▼"}
                    </span>
                  </button>
                </th>
              );
            })}
            <th scope="col" className="px-3 py-2">
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((a) => (
            <Row key={a.id} app={a} actions={actions} />
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Row({ app, actions }: { app: ApplicationListItem; actions: CardActions }) {
  const [editing, setEditing] = useState<Editing>(null);
  const ats = coverageLabel(app.coverage, app.coverageUnmeasured);
  return (
    <Fragment>
      <tr id={`row-${app.id}`} tabIndex={-1} className="border-b border-line align-top last:border-b-0 focus-visible:outline-2 focus-visible:outline-forest-700">
        <td className="px-3 py-2.5 font-semibold">{app.job.company}</td>
        <td className="px-3 py-2.5">
          {hasPack(app) ? (
            <Link href={`/review/${app.id}`} className="hover:text-forest-700 hover:underline">
              {app.job.title}
            </Link>
          ) : (
            app.job.title
          )}
        </td>
        <td className="px-3 py-2.5 text-right tabular-nums">{app.job.fitTotal.toFixed(1)}</td>
        <td className="px-3 py-2.5 text-right tabular-nums">
          {ats ? <span title={ats.title} className={ats.title ? "text-ink-2" : undefined}>{ats.text}</span> : <span className="text-ink-2">—</span>}
        </td>
        <td className="px-3 py-2.5 whitespace-nowrap">{STATUS_LABEL[app.status]}</td>
        <td className="px-3 py-2.5 whitespace-nowrap tabular-nums">
          <DateText app={app} field="applied" onEdit={setEditing} prefix={false} />
        </td>
        <td className="px-3 py-2.5 whitespace-nowrap tabular-nums">
          <DateText app={app} field="followUp" onEdit={setEditing} prefix={false} />
        </td>
        <td className="px-3 py-2.5 whitespace-nowrap tabular-nums">
          <DateText app={app} field="interview" onEdit={setEditing} prefix={false} />
        </td>
        <td className="px-3 py-2">
          <div className="flex items-center justify-end gap-2">
            <div className="flex w-36">
              <MoveSelect app={app} actions={actions} />
            </div>
            <ActionsMenu app={app} actions={actions} onEdit={setEditing} />
          </div>
        </td>
      </tr>
      {editing ? (
        <tr className="border-b border-line bg-mint-50/40">
          <td colSpan={HEADS.length + 1} className="px-3 pb-3">
            <div className="max-w-md">
              <InlineEditor key={editing} app={app} editing={editing} actions={actions} onDone={() => setEditing(null)} />
            </div>
          </td>
        </tr>
      ) : null}
    </Fragment>
  );
}
