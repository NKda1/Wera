"use client";

// The Job Type QA (PRF-07, 1 Dec): one screen of grouped questions, every one of them skippable.
// Used twice: as onboarding's first step, and on Settings to change the answers later. The form
// only edits its state; whoever renders it decides when to save.

import { useId } from "react";

import { placesByRegion, countryName, regionName } from "@/lib/regions";
import type { PersonaOptions, PlaceOption } from "@/lib/types";
import { ChipInput } from "@/lib/ui/ChipInput";
import { ChoiceChip } from "@/lib/ui/Chip";
import { FieldError, Help, Label, Select } from "@/lib/ui/Field";

import {
  EMPLOYMENT_TYPES,
  MAX_DEAL_BREAKERS,
  type PersonaForm,
  REMOTE_OPTIONS,
  SENIORITY_LEVELS,
  toggle,
} from "../_lib/persona";

const legend = "mb-1.5 text-[14px] font-semibold";

export function JobPreferencesForm({
  value,
  onChange,
  options,
  places,
  errors = {},
  headingLevel = 2,
  hideFamilies = false,
}: {
  value: PersonaForm;
  onChange: (next: PersonaForm) => void;
  options: PersonaOptions;
  places: PlaceOption[];
  errors?: Record<string, string>;
  /** 3 inside a card that has its own heading (Settings), so the outline stays in order. */
  headingLevel?: 2 | 3;
  /** 19 Dec: onboarding asks the families in its own "Roles you fit" step, so its QA leaves them out. */
  hideFamilies?: boolean;
}) {
  const id = useId();
  const set = <K extends keyof PersonaForm>(k: K, v: PersonaForm[K]) => onChange({ ...value, [k]: v });

  return (
    <div className="flex flex-col gap-8">
      <Group title="The work" level={headingLevel}>
        {/* 4 Dec (M15): several families, not one. None ticked means "not sure yet". */}
        <fieldset hidden={hideFamilies}>
          <legend className={legend}>Job families</legend>
          <Help className="mt-0">Tick every kind of role you'd take. Leave them all empty if you're not sure yet.</Help>
          <div className="flex flex-wrap gap-2">
            {options.families.map((f) => (
              <ChoiceChip key={f.key} checked={value.families.includes(f.key)} onChange={() => set("families", toggle(value.families, f.key))}>
                {f.label}
              </ChoiceChip>
            ))}
          </div>
          <FieldError>{errors.families ?? errors.family}</FieldError>
        </fieldset>

        <fieldset>
          <legend className={legend}>Kind of contract</legend>
          <div className="flex flex-wrap gap-2">
            {EMPLOYMENT_TYPES.map((t) => (
              <ChoiceChip key={t.id} checked={value.employmentTypes.includes(t.id)} onChange={() => set("employmentTypes", toggle(value.employmentTypes, t.id))}>
                {t.label}
              </ChoiceChip>
            ))}
          </div>
        </fieldset>

        <fieldset>
          <legend className={legend}>Level</legend>
          <div className="flex flex-wrap gap-2">
            {SENIORITY_LEVELS.map((s) => (
              <ChoiceChip key={s.id} checked={value.seniority.includes(s.id)} onChange={() => set("seniority", toggle(value.seniority, s.id))}>
                {s.label}
              </ChoiceChip>
            ))}
          </div>
        </fieldset>

        <fieldset>
          <legend className={legend}>Industries</legend>
          <Help className="mt-0">Jobs in these industries rank a little higher. None is hidden for its industry.</Help>
          <div className="flex flex-wrap gap-2">
            {options.industries.map((i) => (
              <ChoiceChip key={i.code} checked={value.industries.includes(i.code)} onChange={() => set("industries", toggle(value.industries, i.code))}>
                {i.label}
              </ChoiceChip>
            ))}
          </div>
          <FieldError>{errors.industries}</FieldError>
        </fieldset>
      </Group>

      <Group title="Where and how" level={headingLevel}>
        <div>
          <Label htmlFor={`${id}-remote`}>Work mode</Label>
          <Select id={`${id}-remote`} value={value.remote} onChange={(e) => set("remote", e.target.value as PersonaForm["remote"])}>
            <option value="">No preference</option>
            {REMOTE_OPTIONS.map((r) => (
              <option key={r.id} value={r.id}>
                {r.label}
              </option>
            ))}
          </Select>
        </div>

        <div className="flex flex-col gap-3">
          <p className={legend}>Countries</p>
          <Help className="mt-0">Leave them all empty and WERA searches everywhere it covers.</Help>
          {placesByRegion(places).map((group) => (
            <fieldset key={group.region} className="flex flex-col gap-2">
              <legend className="text-small font-semibold">{regionName(group.region)}</legend>
              <div className="flex flex-wrap gap-2">
                {group.codes.map((code) => (
                  <ChoiceChip key={code} checked={value.countries.includes(code)} onChange={() => set("countries", toggle(value.countries, code))}>
                    {countryName(code)}
                  </ChoiceChip>
                ))}
              </div>
            </fieldset>
          ))}
          <FieldError>{errors.countries}</FieldError>
        </div>

        <fieldset>
          <legend className={legend}>Open to relocating?</legend>
          <div className="flex flex-wrap gap-2">
            {(
              [
                ["yes", "Yes"],
                ["no", "No"],
                ["", "Not sure"],
              ] as const
            ).map(([v, label]) => (
              <ChoiceChip key={v || "unsure"} type="radio" name={`${id}-relocate`} checked={value.relocate === v} onChange={() => set("relocate", v)}>
                {label}
              </ChoiceChip>
            ))}
          </div>
        </fieldset>
      </Group>

      <Group title="Deal-breakers" level={headingLevel}>
        <ChipInput
          label="Deal-breakers"
          value={value.dealBreakers}
          onChange={(v) => set("dealBreakers", v)}
          max={MAX_DEAL_BREAKERS}
          variant="outline"
          placeholder="Add a word, like Sales"
          hint="Jobs with these words in the title are hidden, as your profile's exclusions are."
          error={errors.dealBreakers}
        />
      </Group>
    </div>
  );
}

function Group({ title, level, children }: { title: string; level: 2 | 3; children: React.ReactNode }) {
  const Heading = level === 2 ? "h2" : "h3";
  return (
    <section className="flex flex-col gap-5">
      <Heading className={level === 2 ? "text-[18px] font-bold tracking-[-0.01em]" : "text-[15px] font-bold"}>{title}</Heading>
      {children}
    </section>
  );
}
