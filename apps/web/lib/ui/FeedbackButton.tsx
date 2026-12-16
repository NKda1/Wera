"use client";

import { MessageSquare } from "lucide-react";
import { usePathname } from "next/navigation";
import { useId, useState } from "react";

import { api, ApiRequestError } from "../api";
import { Button } from "./Button";
import { Dialog } from "./Dialog";
import { FieldError, Help, Label, Textarea } from "./Field";
import { useToast } from "./Toast";
import { cn } from "./cn";

export const FEEDBACK_MAX = 2000;
const RATINGS = [1, 2, 3, 4, 5] as const;

/** 15 Dec (M46): "Feedback" in the app shell. A message, an optional 1–5 rating and the page's path go to
 *  the agent's `feedback` table (`POST /api/feedback`), which the admin page lists. `compact` is the icon
 *  button in the phone's top bar. */
export function FeedbackButton({ compact = false }: { compact?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      {compact ? (
        <button
          type="button"
          onClick={() => setOpen(true)}
          aria-label="Send feedback"
          title="Send feedback"
          className="flex size-11 shrink-0 items-center justify-center rounded-control text-ink-2 hover:text-forest-900"
        >
          <MessageSquare className="size-5" aria-hidden="true" />
        </button>
      ) : (
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="flex min-h-11 items-center gap-2 text-small font-semibold text-ink-2 underline underline-offset-2 hover:text-forest-900"
        >
          <MessageSquare className="size-4" aria-hidden="true" />
          Feedback
        </button>
      )}
      <FeedbackDialog open={open} onClose={() => setOpen(false)} />
    </>
  );
}

function FeedbackDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const pathname = usePathname();
  const toast = useToast();
  const [message, setMessage] = useState("");
  const [rating, setRating] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const id = useId();

  const close = () => {
    setError(null);
    onClose();
  };
  const send = async () => {
    if (!message.trim()) {
      setError("Write a few words first.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.sendFeedback({ message: message.trim(), rating: rating ?? undefined, page: pathname ?? undefined });
      setMessage("");
      setRating(null);
      onClose();
      toast({ tone: "ok", message: "Thanks. Your feedback was sent." });
    } catch (err) {
      setError(err instanceof ApiRequestError ? err.message : "Couldn't send that. Try again.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={close}
      title="Send feedback"
      description="What works, what doesn't, what you'd want next. The WERA team reads every message."
      footer={
        <>
          <Button variant="secondary" onClick={close}>
            Cancel
          </Button>
          <Button onClick={send} busy={busy}>
            Send
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        <div>
          <Label htmlFor={`${id}-message`}>Your message</Label>
          <Textarea
            id={`${id}-message`}
            rows={5}
            maxLength={FEEDBACK_MAX}
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            invalid={!!error}
            aria-describedby={`${id}-count${error ? ` ${id}-error` : ""}`}
          />
          <Help id={`${id}-count`}>
            {message.length} of {FEEDBACK_MAX} characters. Please leave out personal details.
          </Help>
          {error ? <FieldError id={`${id}-error`}>{error}</FieldError> : null}
        </div>
        <fieldset>
          <legend className="text-small font-semibold text-ink">How is WERA working for you? (optional)</legend>
          <div className="mt-2 flex flex-wrap gap-2">
            {RATINGS.map((n) => (
              <label
                key={n}
                className={cn(
                  "flex size-11 cursor-pointer items-center justify-center rounded-control border text-[15px] font-semibold has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-forest-700",
                  rating === n ? "border-forest-700 bg-mint-100 text-forest-900" : "border-line bg-surface text-ink-2 hover:border-forest-700",
                )}
              >
                <input
                  type="radio"
                  name={`${id}-rating`}
                  value={n}
                  checked={rating === n}
                  onChange={() => setRating(n)}
                  className="sr-only"
                  aria-label={`${n} out of 5`}
                />
                {n}
              </label>
            ))}
          </div>
          <p className="mt-1 text-small text-ink-2">1 is poor, 5 is great.</p>
        </fieldset>
      </div>
    </Dialog>
  );
}
