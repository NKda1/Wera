"use client";

import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { Input, Label, Select } from "@/lib/ui/Field";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/**
 * A CV date: a year, and a month when the person has one (6 Dec). The value is "YYYY" or "YYYY-MM",
 * as the agent stores it (`schemas.cv.YearMonth`), or "" for none. It was `<input type="month">`,
 * which can't hold a year alone: "2025 to Present" could only be saved as some month of 2025, and
 * an imported "2025" showed as blank. The year is held here while it is being typed and passed on
 * once it has four digits, so a half-typed "20" never reaches the CV (or its preview's checks).
 */
export function DateField({
  id,
  label,
  value,
  onChange,
  disabled,
  invalid,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (v: string) => void;
  disabled?: boolean;
  invalid?: boolean;
}) {
  const [fromValue, month = ""] = value ? value.split("-") : ["", ""];
  // The year being typed, for the value it was typed against: a new value from outside wins.
  const [draft, setDraft] = useState({ against: value, year: fromValue });
  const year = draft.against === value ? draft.year : fromValue;
  const whole = /^\d{4}$/.test(year);
  const commit = (nextYear: string, nextMonth: string) => {
    if (!nextYear) onChange("");
    else if (/^\d{4}$/.test(nextYear)) onChange(nextMonth ? `${nextYear}-${nextMonth}` : nextYear);
  };
  return (
    <div>
      <Label htmlFor={id}>{label}</Label>
      <div className="grid grid-cols-[minmax(4.5rem,5.5rem)_minmax(0,1fr)] gap-2">
        <Input
          id={id}
          inputMode="numeric"
          autoComplete="off"
          placeholder="YYYY"
          aria-label={`${label} year`}
          maxLength={4}
          value={year}
          disabled={disabled}
          invalid={invalid}
          onChange={(e) => {
            const next = e.target.value.replace(/\D/g, "").slice(0, 4);
            setDraft({ against: value, year: next });
            commit(next, month);
          }}
        />
        <Select aria-label={`${label} month (optional)`} value={month} disabled={disabled || !whole} onChange={(e) => commit(year, e.target.value)}>
          <option value="">Month</option>
          {MONTHS.map((name, i) => (
            <option key={name} value={String(i + 1).padStart(2, "0")}>
              {name}
            </option>
          ))}
        </Select>
      </div>
    </div>
  );
}

export function IconButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      title={label}
      className="inline-flex size-11 shrink-0 items-center justify-center rounded-control text-ink-2 hover:bg-red-50 hover:text-red-700"
    >
      <Trash2 className="size-4" />
    </button>
  );
}

export function AddButton({ onClick, children }: { onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" onClick={onClick} className="mt-3 inline-flex min-h-11 items-center gap-1.5 rounded-control px-2 text-[14px] font-semibold text-forest-700 hover:bg-mint-100">
      <Plus className="size-4" aria-hidden="true" />
      {children}
    </button>
  );
}
