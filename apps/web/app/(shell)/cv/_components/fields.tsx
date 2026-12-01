import { Plus, Trash2 } from "lucide-react";
import { Input, Label } from "@/lib/ui/Field";

export function MonthField({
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
  return (
    <div>
      <Label htmlFor={id}>{label}</Label>
      <Input id={id} type="month" placeholder="YYYY-MM" pattern="\d{4}-\d{2}" value={value} disabled={disabled} invalid={invalid} onChange={(e) => onChange(e.target.value)} />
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
