"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { CvIssue, CvLineCheck, MasterCV, WritingTarget } from "@/lib/types";
import { Skeleton } from "@/lib/ui/Skeleton";
import { cn } from "@/lib/ui/cn";
import { issueLabel } from "../_lib/editor";

// About a second and a half after typing stops (the plan, 23 Nov): a render is ~120 ms in the agent
// once warm, but a page that redraws on every word is harder to read than one that waits.
export const PREVIEW_DELAY_MS = 1500;

export type PreviewState = {
  pages: string[];
  issues: CvIssue[];
  rendering: boolean;
  lines: Record<string, CvLineCheck>;
  summary?: WritingTarget;
  skills?: WritingTarget;
};

/** CV-10: the CV in the editor rendered through RenderCV, newest request winning. A CV that doesn't
 *  render keeps the last pages and line checks it did, so a half-typed line doesn't blank the page.
 *  With the pane closed only the line checks are asked for. */
export function usePreview(cv: MasterCV, withPages: boolean): PreviewState {
  const [state, setState] = useState<PreviewState>({ pages: [], issues: [], rendering: true, lines: {} });
  const seq = useRef(0);
  const answered = useRef(false);
  const asked = useRef(withPages);
  const body = JSON.stringify(cv);

  useEffect(() => {
    const mine = ++seq.current;
    setState((s) => ({ ...s, rendering: true }));
    // The first render at once; after that, once typing pauses. 7 Dec (M26): and at once when the
    // pages are first asked for — opening "Preview CV" shouldn't wait out a typing pause.
    const delay = answered.current && asked.current === withPages ? PREVIEW_DELAY_MS : 0;
    asked.current = withPages;
    const t = setTimeout(async () => {
      try {
        const out = await api.previewCv(JSON.parse(body) as MasterCV, { pages: withPages });
        if (mine !== seq.current) return;
        answered.current = true;
        setState((s) => ({
          pages: out.pages.length ? out.pages : s.pages,
          issues: out.issues,
          rendering: false,
          lines: out.issues.length && !Object.keys(out.lines).length ? s.lines : out.lines,
          summary: out.summary ?? s.summary,
          skills: out.skills ?? s.skills,
        }));
      } catch (e) {
        if (mine === seq.current)
          setState((s) => ({ ...s, rendering: false, issues: [{ message: e instanceof Error ? e.message : "Couldn't render the preview." }] }));
      }
    }, delay);
    return () => clearTimeout(t);
  }, [body, withPages]);

  return state;
}

/** The rendered pages and what stops them rendering. 7 Dec (M26): shown in the "Preview CV" dialog,
 *  whose title names it, so the heading is gone; an issue with a field to go to is a button. */
export function PreviewPane({ preview, onIssue }: { preview: PreviewState; onIssue: (issue: CvIssue) => void }) {
  const { pages, issues, rendering } = preview;
  return (
    <section id="cv-preview" aria-label="Preview" aria-busy={rendering || undefined} className="space-y-3">
      <p className="text-small text-ink-2" aria-live="polite">
        {rendering
          ? "Updating…"
          : issues.length
            ? "Fix the CV to update the preview."
            : `${pages.length} page${pages.length === 1 ? "" : "s"}, as a general CV prints`}
      </p>
      {issues.length ? (
        <ul className="space-y-1 text-small text-red-700" role="alert">
          {issues.map((issue, i) => (
            <li key={i}>
              {issue.where ? (
                <button type="button" className="text-left font-semibold underline underline-offset-2" onClick={() => onIssue(issue)}>
                  {issueLabel(issue)}
                </button>
              ) : (
                issue.message
              )}
            </li>
          ))}
        </ul>
      ) : null}
      {pages.length ? (
        pages.map((src, i) => (
          // A data: URL of a page RenderCV just drew; next/image has nothing to optimise here.
          <img
            key={i}
            src={src}
            alt={`Page ${i + 1} of your CV`}
            className={cn("w-full border-2 border-edge bg-white shadow-hard transition-opacity", (rendering || issues.length > 0) && "opacity-60")}
          />
        ))
      ) : (
        <Skeleton className="aspect-[1/1.414] w-full" />
      )}
      <p className="text-small text-ink-2">
        Every line and skill, in the default theme. Each pack&apos;s CV is tailored from this and picks its own lines; your email and phone print as last saved.
      </p>
    </section>
  );
}
