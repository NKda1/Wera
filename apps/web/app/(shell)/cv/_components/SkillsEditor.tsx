"use client";

import { ArrowLeft, ArrowRight, GripVertical, Plus, X } from "lucide-react";
import { useState } from "react";
import { withSkill } from "@/lib/upskills";
import type { CvInsights, MasterCV, SkillLevel } from "@/lib/types";
import { Button } from "@/lib/ui/Button";
import { ChipInput } from "@/lib/ui/ChipInput";
import { Input, Label, Select } from "@/lib/ui/Field";
import { cn } from "@/lib/ui/cn";
import { cleanAliases, cvSkillGroups, fieldId, groupSkills, hasSkillGroups, moveSkill, neighbour, openSuggestions, skillsCount } from "../_lib/editor";
import { AddButton, IconButton } from "./fields";

type Edit = (fn: (d: MasterCV) => void) => void;

/** CV-12 (23 Nov): the skills as chips, grouped by the kind the posts give them, with how many recent
 *  jobs ask for each. 6 Dec: a CV that lays its skills out in its own groups ("Languages: …") is
 *  shown under those headers instead, the way it prints, ungrouped ones under "Other skills", with
 *  an "Add skill" per group; a skill's group is edited in its panel. Drag a chip onto another in its group to reorder (or "Move earlier / later"
 *  in its editor, the keyboard's way); open one to edit its name, aliases and level. Upskills' quick
 *  wins the CV backs are offered to add. Adding goes through the ordinary save, which never deletes
 *  anything (CV-08), and uses the same rule as Upskills' "Add to my skills" (`withSkill`). */
export function SkillsEditor({
  cv,
  edit,
  insights,
  rescore,
}: {
  cv: MasterCV;
  edit: Edit;
  insights?: CvInsights | null;
  rescore?: string | null;
}) {
  const [openAt, setOpenAt] = useState<number | null>(null);
  const [dragging, setDragging] = useState<{ index: number; group: string } | null>(null);
  const [draft, setDraft] = useState("");
  const byCv = hasSkillGroups(cv.skills);
  const groups = byCv ? cvSkillGroups(cv.skills, insights) : groupSkills(cv.skills, insights).map((g) => ({ ...g, group: undefined }));
  const groupNames = [...new Set(cv.skills.map((s) => s.group?.trim()).filter((g): g is string => !!g))];
  const limit = insights?.skillsLimit ?? 15;
  const count = skillsCount(cv.skills, limit);
  const suggestions = openSuggestions(cv.skills, insights?.suggestions ?? []);

  const add = (term: string) => {
    const name = term.trim();
    if (!name) return;
    edit((d) => {
      d.skills = withSkill(d, name).skills.map((s) => (s.name === name && !s.level ? { ...s, level: "proficient" } : s));
    });
    setDraft("");
  };
  /** A blank skill in `group`, opened to type its name (6 Dec). */
  const addTo = (group: string | null) => {
    setOpenAt(cv.skills.length);
    edit((d) => void d.skills.push({ name: "", level: "proficient", ...(group ? { group } : {}) }));
  };
  const move = (from: number, to: number | null) => {
    if (to === null) return;
    edit((d) => void (d.skills = moveSkill(d.skills, from, to)));
    setOpenAt(to);
  };

  return (
    <div>
      <p className={cn("text-small", count.over ? "text-amber-700" : "text-ink-2")} aria-live="polite">
        <span className="font-semibold tabular-nums">
          {count.count} / {limit}
        </span>{" "}
        · {count.text}
      </p>

      <div className="mt-4 space-y-4">
        {groups.map((g) => (
          <div key={g.id} role="group" aria-label={g.label}>
            <p className="mb-1.5 text-small font-semibold text-ink-2">{g.label}</p>
            <ul className="flex flex-wrap gap-1.5">
              {g.items.map(({ skill, index, jobs }) => (
                <li
                  key={`${index}-${skill.name}`}
                  draggable
                  onDragStart={(e) => {
                    setDragging({ index, group: g.id });
                    e.dataTransfer.effectAllowed = "move";
                    e.dataTransfer.setData("text/plain", skill.name);
                  }}
                  onDragEnd={() => setDragging(null)}
                  onDragOver={(e) => {
                    if (dragging && dragging.group === g.id && dragging.index !== index) e.preventDefault();
                  }}
                  onDrop={(e) => {
                    e.preventDefault();
                    if (dragging && dragging.group === g.id) move(dragging.index, index);
                    setDragging(null);
                  }}
                  className={cn(dragging?.index === index && "opacity-50")}
                >
                  <button
                    type="button"
                    aria-expanded={openAt === index}
                    aria-controls="skill-editor"
                    onClick={() => setOpenAt(openAt === index ? null : index)}
                    title={skill.aliases?.length ? `Also: ${skill.aliases.join(", ")}` : undefined}
                    className={cn(
                      "inline-flex min-h-9 max-w-full cursor-grab items-center gap-1.5 border px-2 text-small [overflow-wrap:anywhere] active:cursor-grabbing pointer-coarse:min-h-11",
                      openAt === index ? "border-forest-700 bg-mint-100" : "border-line bg-surface hover:border-forest-700",
                      !skill.name.trim() && "border-dashed",
                    )}
                  >
                    <GripVertical className="size-3.5 shrink-0 text-ink-2" aria-hidden="true" />
                    <span className="font-semibold text-ink">{skill.name || "New skill"}</span>
                    {skill.aliases?.length ? <span className="text-ink-2">+{skill.aliases.length}</span> : null}
                    {jobs !== null ? (
                      <span className="text-ink-2 tabular-nums">
                        · {jobs} job{jobs === 1 ? "" : "s"}
                      </span>
                    ) : null}
                  </button>
                </li>
              ))}
            </ul>
            {openAt !== null && g.items.some((x) => x.index === openAt) && cv.skills[openAt] ? (
              <SkillPanel
                index={openAt}
                cv={cv}
                edit={edit}
                earlier={neighbour(g.items, openAt, -1)}
                later={neighbour(g.items, openAt, 1)}
                onMove={move}
                onClose={() => setOpenAt(null)}
                groups={byCv ? groupNames : null}
              />
            ) : null}
            {byCv && g.group !== undefined ? <AddButton onClick={() => addTo(g.group ?? null)}>Add skill to {g.label}</AddButton> : null}
          </div>
        ))}
      </div>

      <form
        className="mt-4 flex max-w-md gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          add(draft);
        }}
      >
        <label htmlFor="add-skill" className="sr-only">
          Add a skill
        </label>
        <Input id="add-skill" value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="Add a skill: SQL, Excel, IFRS…" />
        <Button type="submit" variant="secondary" disabled={!draft.trim()}>
          <Plus className="size-4" aria-hidden="true" />
          Add
        </Button>
      </form>

      {suggestions.length ? (
        <div className="mt-5" role="group" aria-label="Suggested skills">
          <p className="text-[14px] font-semibold">Your CV already shows these; the jobs ask for them</p>
          <p className="text-small text-ink-2">From Upskills&apos; quick wins: listing a skill your lines back is the cheapest ATS point there is.</p>
          <ul className="mt-2 space-y-2">
            {suggestions.slice(0, 6).map((s) => (
              <li key={s.term} className="flex flex-wrap items-center gap-x-3 gap-y-1 border-2 border-edge px-3 py-2">
                <Button variant="secondary" className="min-h-9 px-3" onClick={() => add(s.term)}>
                  <Plus className="size-4" aria-hidden="true" />
                  Add &lsquo;{s.term}&rsquo;
                </Button>
                <span className="text-small text-ink-2">
                  {s.jobs} job{s.jobs === 1 ? "" : "s"} ask{s.jobs === 1 ? "s" : ""}
                  {s.line ? <> · shown in &ldquo;{s.line.length > 90 ? `${s.line.slice(0, 89)}…` : s.line}&rdquo;</> : null}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {rescore ? (
        <p className="mt-4 border border-amber-100 bg-amber-50 px-3 py-2 text-small text-amber-700" role="status">
          {rescore}
        </p>
      ) : null}

      <fieldset className="mt-6">
        <legend className="mb-1.5 text-[14px] font-semibold">Languages</legend>
        <ul className="space-y-2">
          {cv.languages.map((l, i) => (
            <li key={i} className="grid grid-cols-[1fr_auto] gap-2 @lg:grid-cols-[1fr_1fr_auto]">
              <Input aria-label={`Language ${i + 1}`} value={l.name} onChange={(e) => edit((d) => void (d.languages[i].name = e.target.value))} />
              <Input
                aria-label={`${l.name || "Language"} level`}
                value={l.level}
                onChange={(e) => edit((d) => void (d.languages[i].level = e.target.value))}
                placeholder="Native, fluent…"
                className="col-span-2 row-start-2 @lg:col-span-1 @lg:row-start-auto"
              />
              <IconButton label={`Remove ${l.name || "language"}`} onClick={() => edit((d) => void d.languages.splice(i, 1))} />
            </li>
          ))}
        </ul>
        <AddButton onClick={() => edit((d) => void d.languages.push({ name: "", level: "" }))}>Add language</AddButton>
      </fieldset>
    </div>
  );
}

function SkillPanel({
  index,
  cv,
  edit,
  earlier,
  later,
  onMove,
  onClose,
  groups,
}: {
  index: number;
  cv: MasterCV;
  edit: Edit;
  earlier: number | null;
  later: number | null;
  onMove: (from: number, to: number | null) => void;
  onClose: () => void;
  /** The CV's own groups to pick from, or null on a CV that doesn't group its skills. */
  groups: string[] | null;
}) {
  const s = cv.skills[index];
  return (
    <div id="skill-editor" className="mt-2 border border-forest-700 bg-mint-50 p-3" role="group" aria-label={`Edit ${s.name || "skill"}`}>
      <div className="grid gap-3 @xl:grid-cols-[1fr_160px]">
        <div>
          <Label htmlFor={fieldId(`skills.${index}.name`)}>Skill</Label>
          <Input id={fieldId(`skills.${index}.name`)} value={s.name} onChange={(e) => edit((d) => void (d.skills[index].name = e.target.value))} autoFocus />
        </div>
        <div>
          <Label htmlFor={`skill-${index}-level`}>Level</Label>
          <Select
            id={`skill-${index}-level`}
            value={s.level ?? ""}
            onChange={(e) => edit((d) => void (d.skills[index].level = (e.target.value || undefined) as SkillLevel | undefined))}
          >
            <option value="">No level</option>
            <option value="familiar">Familiar</option>
            <option value="proficient">Proficient</option>
            <option value="expert">Expert</option>
          </Select>
        </div>
      </div>
      <div className="mt-3 max-w-sm">
        <Label htmlFor={`skill-${index}-group`}>Group</Label>
        <Input
          id={`skill-${index}-group`}
          list={`skill-${index}-groups`}
          maxLength={40}
          value={s.group ?? ""}
          placeholder={groups ? "Other skills" : "None: one list"}
          onChange={(e) => edit((d) => void (d.skills[index].group = e.target.value.trim() ? e.target.value : undefined))}
        />
        <datalist id={`skill-${index}-groups`}>
          {(groups ?? []).map((g) => (
            <option key={g} value={g} />
          ))}
        </datalist>
      </div>
      <div className="mt-3">
        <ChipInput
          label="Aliases"
          hint="Other ways posts write it, so matching finds it: Postgres for PostgreSQL."
          compact
          value={s.aliases ?? []}
          onChange={(aliases) => edit((d) => void (d.skills[index].aliases = cleanAliases(d.skills[index].name, aliases)))}
          placeholder="Add an alias"
        />
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button variant="ghost" className="min-h-9 px-3" disabled={earlier === null} onClick={() => onMove(index, earlier)}>
          <ArrowLeft className="size-4" aria-hidden="true" />
          Move earlier
        </Button>
        <Button variant="ghost" className="min-h-9 px-3" disabled={later === null} onClick={() => onMove(index, later)}>
          Move later
          <ArrowRight className="size-4" aria-hidden="true" />
        </Button>
        <span className="ml-auto flex gap-2">
          <Button
            variant="danger"
            className="min-h-9 px-3"
            onClick={() => {
              edit((d) => void d.skills.splice(index, 1));
              onClose();
            }}
          >
            Remove {s.name || "skill"}
          </Button>
          <button type="button" onClick={onClose} aria-label="Close" className="inline-flex size-9 items-center justify-center hover:bg-mint-100">
            <X className="size-4" />
          </button>
        </span>
      </div>
    </div>
  );
}
