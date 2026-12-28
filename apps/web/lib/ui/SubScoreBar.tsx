/** 19 Dec (launch look): green, or amber when this is the weakest of the sub-scores. */
export function subScoreFill(weakest: boolean): string {
  return weakest ? "bg-amber-500" : "bg-accent";
}

/** The key of the lowest score, or null when two share the lowest (or there are none). */
export function weakestOf(scores: Record<string, number>): string | null {
  const ranked = Object.entries(scores).sort((a, b) => a[1] - b[1]);
  if (!ranked.length || (ranked.length > 1 && ranked[0][1] === ranked[1][1])) return null;
  return ranked[0][0];
}

// An outlined track with quiet dots in its empty part.
export function SubScoreBar({ label, score, weakest = false }: { label: string; score: number; weakest?: boolean }) {
  const shown = Math.round(score);
  return (
    <div className="grid grid-cols-[88px_1fr_20px] items-center gap-3 text-small">
      <span className="text-ink-2">{label}</span>
      <span className="h-3 overflow-hidden rounded-none border-2 border-edge bg-surface bg-dots-soft" aria-hidden="true">
        <span className={`block h-full rounded-none ${subScoreFill(weakest)}`} style={{ width: `${Math.max(0, Math.min(10, score)) * 10}%` }} />
      </span>
      <span className="text-right font-mono font-semibold tabular-nums" aria-label={`${label} ${shown} out of 10`}>
        {shown}
      </span>
    </div>
  );
}
