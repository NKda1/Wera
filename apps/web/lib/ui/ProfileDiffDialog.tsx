"use client";

// PRF-04: regenerating from the CV never overwrites silently. Every field that would change is
// shown — added chips with a +, removed chips struck through — and the person chooses "keep mine"
// or "use new" per field. Nothing is saved until they press Accept.
//
// 6 Dec (M23): shared, and asks for the proposal itself, so the CV page can open it after a save
// (the user: changes on the Master CV didn't reach the search profile, so searches came back
// without the skills just added) as well as the Jobs screen's "Regenerate from CV". It replaced
// that screen's own dialog and the CV page's "your profile still comes from the old CV" banner.

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { changedFields, type Choice, defaultChoices, isList, keptMine, LABELS, merged } from "@/lib/profileDiff";
import type { ProfileProposalResult, SearchProfile } from "@/lib/types";
import { Button } from "./Button";
import { Chip, ChipList } from "./Chip";
import { cn } from "./cn";
import { Dialog } from "./Dialog";
import { useToast } from "./Toast";

type Loaded = { result: ProfileProposalResult; current: SearchProfile };

export function ProfileDiffDialog({
  open,
  onClose,
  onAccepted,
  current,
  quiet = false,
  onBusy,
}: {
  open: boolean;
  onClose: () => void;
  /** After the new profile is saved. */
  onAccepted?: (profile: SearchProfile) => void;
  /** The saved profile, when the opener has it; else it is read alongside the proposal. */
  current?: SearchProfile;
  /** After a CV save: nothing at all when the proposal changes nothing, and no error toast — the
   *  save itself succeeded, and the Jobs screen can regenerate any time. */
  quiet?: boolean;
  /** While the proposal is being written (a model call), for the opener's button. */
  onBusy?: (busy: boolean) => void;
}) {
  const router = useRouter();
  const toast = useToast();
  const [loaded, setLoaded] = useState<Loaded>();
  const [choices, setChoices] = useState<Record<string, Choice>>({});
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) {
      setLoaded(undefined);
      return;
    }
    let stopped = false;
    onBusy?.(true);
    Promise.all([api.generateProfile(), current ? Promise.resolve(current) : api.getProfile()]).then(
      ([result, saved]) => {
        if (stopped) return;
        onBusy?.(false);
        if (quiet && !changedFields(result).length) return onClose();
        setChoices(defaultChoices(result));
        setLoaded({ result, current: saved });
      },
      (err: unknown) => {
        if (stopped) return;
        onBusy?.(false);
        if (!quiet) toast({ tone: "error", message: err instanceof Error ? err.message : "Couldn't propose a profile." });
        onClose();
      },
    );
    return () => {
      stopped = true;
    };
    // Asked once each time it opens; the callbacks and `current` are the opener's of that moment.
  }, [open]);

  if (!open || !loaded) return null;
  const { result } = loaded;
  const fields = changedFields(result);

  const save = async (profile: SearchProfile, message: string) => {
    setSaving(true);
    try {
      await api.putProfile(profile);
      toast({ tone: "ok", message });
      router.refresh();
      onAccepted?.(profile);
      onClose();
    } catch (err) {
      toast({ tone: "error", message: err instanceof Error ? err.message : "Couldn't save the profile." });
    } finally {
      setSaving(false);
    }
  };
  const accept = () =>
    save(
      merged(loaded.current, result, choices),
      fields.length ? "Search profile saved. The next search uses it." : "Profile marked up to date with your CV.",
    );
  const keep = () => save(keptMine(loaded.current, result), "Kept your search profile as it was.");

  return (
    <Dialog
      open
      onClose={onClose}
      size="lg"
      title="Your search profile, from this CV"
      description={`Proposed from master CV v${result.cvVersion}. Searches use the profile, not the CV directly. Choose what to take, field by field — where you search, remote and how recent stay as you set them, unless your job preferences say otherwise.`}
      footer={
        <>
          {fields.length ? (
            <Button variant="secondary" onClick={keep} disabled={saving}>
              Keep mine
            </Button>
          ) : (
            <Button variant="secondary" onClick={onClose}>
              Cancel
            </Button>
          )}
          {/* With nothing to change, saving still records the CV version it was checked against —
              which is the only thing that clears the "this profile came from v4" note. */}
          <Button onClick={accept} busy={saving}>
            {fields.length ? "Accept" : "Mark up to date"}
          </Button>
        </>
      }
    >
      {!fields.length ? (
        <p className="text-ink-2">Your profile already matches your CV — there&apos;s nothing to change.</p>
      ) : (
        <ul className="grid gap-4">
          {fields.map((field) => {
            const change = result.diff[field];
            const choice = choices[field];
            return (
              <li key={field} className="rounded-card border border-line p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-[15px] font-bold">{LABELS[field] ?? field}</p>
                  <div className="inline-flex rounded-control border border-line bg-mint-50 p-1" role="radiogroup" aria-label={`${LABELS[field] ?? field}: which version to keep`}>
                    {(["mine", "new"] as const).map((option) => (
                      <button
                        key={option}
                        type="button"
                        role="radio"
                        aria-checked={choice === option}
                        onClick={() => setChoices((c) => ({ ...c, [field]: option }))}
                        className={cn(
                          "min-h-8 rounded-none px-3 text-small font-semibold pointer-coarse:min-h-11",
                          choice === option ? "bg-surface text-forest-900 shadow-sm" : "text-ink-2 hover:text-ink",
                        )}
                      >
                        {option === "mine" ? "Keep mine" : "Use new"}
                      </button>
                    ))}
                  </div>
                </div>

                {isList(change) ? (
                  <div className="mt-3 grid gap-2">
                    {change.added.length ? (
                      <ChipList>
                        {change.added.map((item) => (
                          <Chip key={item} variant="mint">
                            + {item}
                          </Chip>
                        ))}
                      </ChipList>
                    ) : null}
                    {change.removed.length ? (
                      <ChipList>
                        {change.removed.map((item) => (
                          <Chip key={item} variant="outline" className="line-through decoration-ink-2">
                            {item}
                          </Chip>
                        ))}
                      </ChipList>
                    ) : null}
                    {change.kept.length ? <p className="text-small text-ink-2">Unchanged: {change.kept.join(", ")}</p> : null}
                  </div>
                ) : (
                  <p className="mt-3 text-[15px]">
                    <span className="text-ink-2 line-through">{change.from}</span> <span aria-hidden="true">→</span>{" "}
                    <span className="font-semibold">{change.to}</span>
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </Dialog>
  );
}
