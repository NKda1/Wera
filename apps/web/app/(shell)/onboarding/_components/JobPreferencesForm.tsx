"use client";

// The Job Type QA (PRF-07, 1 Dec): one screen of grouped questions, every one of them skippable.
// Used twice: as onboarding's first step, and on Settings to change the answers later. The form
// only edits its state; whoever renders it decides when to save.

import { useId } from "react";

import { countriesByRegion, countryName, regionName } from "@/lib/regions";
import type { PersonaOptions, SiteOption } from "@/lib/types";
import { ChipInput } from "@/lib/ui/ChipInput";
import { Checkbox, FieldError, Help, Label, Select } from "@/lib/ui/Field";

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
  sites,
  errors = {},
  headingLevel = 2,
}: {
  value: PersonaForm;
  onChange: (next: PersonaForm) => void;
  options: PersonaOptions;
  sites: SiteOption[];
  errors?: Record<string, string>;
  /** 3 inside a card that has its own heading (Settings), so the outline stays in order. */
  headingLevel?: 2 | 3;
}) {
  const id = useId();
  const set = <K extends keyof PersonaForm>(k: K, v: PersonaForm[K]) => onChange({ ...value, [k]: v });

  return (
    <div className="flex flex-col gap-8">
      <Group title="The work" level={headingLevel}>
        {/* 4 Dec (M15): several families, not one. None ticked means "not sure yet". */}
        <fieldset>
          <legend className={legend}>Job families</legend>
          <Help className="mt-0">Tick every kind of role you'd take. Leave them all empty if you're not sure yet.</Help>
          <div className="grid gap-x-3 sm:grid-cols-2">
            {options.families.map((f) => (
              <Checkbox key={f.key} label={f.label} checked={value.families.includes(f.key)} onChange={() => set("families", toggle(value.families, f.key))} />
            ))}
          </div>
          <FieldError>{errors.families ?? errors.family}</FieldError>
        </fieldset>

        <fieldset>
          <legend className={legend}>Kind of contract</legend>
          <div className="grid gap-x-3 sm:grid-cols-2">
            {EMPLOYMENT_TYPES.map((t) => (
              <Checkbox
                key={t.id}
                label={t.label}
                checked={value.employmentTypes.includes(t.id)}
                onChange={() => set("employmentTypes", toggle(value.employmentTypes, t.id))}
              />
            ))}
          </div>
        </fieldset>

        <fieldset>
          <legend className={legend}>Level</legend>
          <div className="grid grid-cols-2 gap-x-3 sm:grid-cols-4">
            {SENIORITY_LEVELS.map((s) => (
              <Checkbox key={s.id} label={s.label} checked={value.seniority.includes(s.id)} onChange={() => set("seniority", toggle(value.seniority, s.id))} />
            ))}
          </div>
        </fieldset>

        <fieldset>
          <legend className={legend}>Industries</legend>
          <Help className="mt-0">Jobs in these industries rank a little higher. None is hidden for its industry.</Help>
          <div className="grid gap-x-3 sm:grid-cols-2">
            {options.industries.map((i) => (
              <Checkbox key={i.code} label={i.label} checked={value.industries.includes(i.code)} onChange={() => set("industries", toggle(value.industries, i.code))} />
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
          {countriesByRegion(sites).map((group) => (
            <fieldset key={group.region} className="flex flex-col gap-2">
              <legend className="text-small font-semibold">{regionName(group.region)}</legend>
              <div className="flex flex-wrap gap-2">
                {group.codes.map((code) => (
                  <label key={code} className="flex min-h-11 items-center gap-2 border border-line bg-surface px-3 text-[15px]">
                    <input type="checkbox" checked={value.countries.includes(code)} onChange={() => set("countries", toggle(value.countries, code))} />
                    {countryName(code)}
                  </label>
                ))}
              </div>
            </fieldset>
          ))}
          <FieldError>{errors.countries}</FieldError>
        </div>

        <fieldset>
          <legend className={legend}>Open to relocating?</legend>
          <div className="flex flex-wrap gap-x-5">
            {(
              [
                ["yes", "Yes"],
                ["no", "No"],
                ["", "Not sure"],
              ] as const
            ).map(([v, label]) => (
              <label key={v || "unsure"} className="flex min-h-11 items-center gap-2 text-[15px]">
                <input type="radio" name={`${id}-relocate`} checked={value.relocate === v} onChange={() => set("relocate", v)} />
                {label}
              </label>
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
