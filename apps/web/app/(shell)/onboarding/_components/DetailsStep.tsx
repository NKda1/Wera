"use client";

import { placesByRegion, countryName, regionName } from "@/lib/regions";
import { STUDY_FIELDS, type StudyFieldId } from "@/lib/studyFields";
import type { PlaceOption } from "@/lib/types";
import { Button } from "@/lib/ui/Button";
import { Help, Label, Select } from "@/lib/ui/Field";
import { ChoiceChip } from "@/lib/ui/Chip";

// Onboarding's first step (19 Dec): what you studied and where you're based. Both stay in the page: the
// field pre-ticks "Roles you fit", the country pre-fills the QA's countries, and both are saved with the
// persona at the roles step. No name (the CV carries it) and no graduation year (the CV's dates do).
export function DetailsStep({
  field,
  onField,
  country,
  onCountry,
  places,
  onContinue,
}: {
  field: StudyFieldId | undefined;
  onField: (f: StudyFieldId) => void;
  country: string;
  onCountry: (code: string) => void;
  places: PlaceOption[];
  onContinue: () => void;
}) {
  return (
    <section className="flex flex-col gap-6" aria-labelledby="details-title">
      <div className="flex flex-col gap-2">
        <h1 id="details-title" className="text-[28px] font-bold tracking-[-0.02em]">
          A couple of details first
        </h1>
        <p className="text-[15px] text-ink-2">They point WERA at the right roles before it reads your CV. You can change both later.</p>
      </div>
      <fieldset className="min-w-0">
        <legend className="mb-3 text-[14px] font-semibold">What did you study?</legend>
        <div className="flex flex-wrap gap-2">
          {STUDY_FIELDS.map((f) => (
            <ChoiceChip key={f.id} type="radio" name="study-field" checked={field === f.id} onChange={() => onField(f.id)}>
              {f.label}
            </ChoiceChip>
          ))}
        </div>
      </fieldset>
      <div className="max-w-sm">
        <Label htmlFor="based-in">Where are you based?</Label>
        <Select id="based-in" value={country} onChange={(e) => onCountry(e.target.value)}>
          <option value="">Choose a country</option>
          {placesByRegion(places).map((group) => (
            <optgroup key={group.region} label={regionName(group.region)}>
              {group.codes.map((code) => (
                <option key={code} value={code}>
                  {countryName(code)}
                </option>
              ))}
            </optgroup>
          ))}
        </Select>
        <Help>WERA searches here first; add more countries in a later step.</Help>
      </div>
      <div>
        <Button onClick={onContinue}>Continue</Button>
      </div>
    </section>
  );
}
