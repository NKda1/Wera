"use client";

import { X } from "lucide-react";
import { useEffect, useId, useRef, type ReactNode } from "react";
import { cn } from "./cn";

/** Native <dialog> as a modal: the browser handles focus trapping, Esc and inertness. */
export function Dialog({
  open,
  onClose,
  title,
  description,
  children,
  footer,
  size = "md",
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  size?: "sm" | "md" | "lg" | "xl";
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (open && !el.open) el.showModal();
    if (!open && el.open) el.close();
  }, [open]);

  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      onClose={onClose}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose();
      }}
      className={cn(
        "m-auto max-h-[calc(100dvh-32px)] w-[calc(100vw-32px)] overflow-hidden rounded-card border border-line bg-surface p-0 shadow-pop",
        // 7 Dec (M26): `xl` for the CV preview — wide, and tall from the start, so the pages don't
        // jump the dialog's height as they render.
        size === "sm" ? "max-w-md" : size === "md" ? "max-w-xl" : size === "lg" ? "max-w-3xl" : "h-[calc(100dvh-32px)] max-w-5xl",
      )}
    >
      {open ? (
        <div className={cn("flex max-h-[calc(100dvh-34px)] flex-col", size === "xl" && "h-full")}>
          <div className="flex items-start justify-between gap-4 border-b border-line px-4 pt-5 pb-4 sm:px-6">
            <div>
              <h2 id={titleId} className="text-h2">
                {title}
              </h2>
              {description ? <div className="mt-1 text-small text-ink-2">{description}</div> : null}
            </div>
            <button
              type="button"
              onClick={onClose}
              className="-mt-1 -mr-2 inline-flex size-11 shrink-0 items-center justify-center rounded-control text-ink-2 hover:bg-mint-100 hover:text-ink"
              aria-label="Close"
            >
              <X className="size-5" />
            </button>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6">{children}</div>
          {/* On a phone the footer is a column: its note on top, then each button full width, the
              primary (written last) first — side by side they wrapped into a ragged right-aligned
              pile, and a long label was cut off by the dialog's edge. */}
          {footer ? (
            <div className="flex flex-col-reverse gap-2 border-t border-line bg-mint-50 px-4 py-4 *:max-sm:w-full sm:flex-row sm:flex-wrap sm:justify-end sm:px-6 [&>span]:max-sm:order-last">
              {footer}
            </div>
          ) : null}
        </div>
      ) : null}
    </dialog>
  );
}
