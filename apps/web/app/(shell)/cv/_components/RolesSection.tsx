import type { CvInsights, CvLineCheck, MasterCV, Role } from "@/lib/types";
import { Chip } from "@/lib/ui/Chip";
import { ChipInput } from "@/lib/ui/ChipInput";
import { Checkbox, FieldError, Input, Label, Textarea } from "@/lib/ui/Field";
import { fieldId, savedText } from "../_lib/editor";
import { AddButton, DateField, IconButton } from "./fields";
import { LineChecks } from "./LineChecks";

export type Kind = "experience" | "projects";

const pad = (n: number) => String(n).padStart(2, "0");

/** CV-04: ids are assigned once and never change when text is edited. */
export function nextBulletId(role: Role): string {
  const max = role.bullets.reduce((m, b) => {
    const n = Number(b.id.slice(role.id.length + 1));
    return b.id.startsWith(`${role.id}-`) && Number.isFinite(n) ? Math.max(m, n) : m;
  }, 0);
  return `${role.id}-${pad(max + 1)}`;
}

export function nextRoleId(cv: MasterCV, kind: Kind): string {
  const prefix = kind === "experience" ? "exp" : "prj";
  const taken = new Set([...cv.experience, ...cv.projects].map((r) => r.id));
  let n = (kind === "experience" ? cv.experience : cv.projects).length + 1;
  while (taken.has(`${prefix}-${n}`)) n++;
  return `${prefix}-${n}`;
}

/** The roles or projects, each line with its checks under it (CV-11). */
export function RolesSection({
  kind,
  cv,
  saved,
  edit,
  err,
  checks,
  insights,
}: {
  kind: Kind;
  cv: MasterCV;
  saved: MasterCV;
  edit: (fn: (d: MasterCV) => void) => void;
  err: (p: string) => string | undefined;
  checks: Record<string, CvLineCheck>;
  insights?: CvInsights | null;
}) {
  const list = cv[kind];
  return (
    <>
      <ul className="space-y-5">
        {list.map((role, ri) => {
          const path = `${kind}.${ri}`;
          const present = role.end === "present";
          return (
            <li key={role.id} className="rounded-none border border-line p-4">
              <div className="mb-3 flex items-center justify-between gap-2">
                <Chip variant="source">{role.id}</Chip>
                <IconButton label={`Remove ${role.title || "role"}`} onClick={() => edit((d) => void d[kind].splice(ri, 1))} />
              </div>
              <div className="grid gap-3 @xl:grid-cols-2">
                <div>
                  <Label htmlFor={fieldId(`${path}.title`)}>{kind === "experience" ? "Title" : "Your role"}</Label>
                  <Input id={fieldId(`${path}.title`)} value={role.title} onChange={(e) => edit((d) => void (d[kind][ri].title = e.target.value))} invalid={!!err(`${path}.title`)} />
                  <FieldError>{err(`${path}.title`)}</FieldError>
                </div>
                <div>
                  <Label htmlFor={fieldId(`${path}.org`)}>{kind === "experience" ? "Organisation" : "Project"}</Label>
                  <Input id={fieldId(`${path}.org`)} value={role.org} onChange={(e) => edit((d) => void (d[kind][ri].org = e.target.value))} invalid={!!err(`${path}.org`)} />
                  <FieldError>{err(`${path}.org`)}</FieldError>
                </div>
                <div>
                  <Label htmlFor={fieldId(`${path}.location`)}>Location</Label>
                  <Input id={fieldId(`${path}.location`)} value={role.location ?? ""} onChange={(e) => edit((d) => void (d[kind][ri].location = e.target.value || undefined))} />
                </div>
                {/* Its own container: two month fields need ~320px between them. */}
                <div className="@container">
                  <div className="grid gap-3 @xs:grid-cols-2">
                    <DateField
                      id={fieldId(`${path}.start`)}
                      label="Start"
                      value={role.start}
                      invalid={!!err(`${path}.start`)}
                      onChange={(v) => edit((d) => void (d[kind][ri].start = v as Role["start"]))}
                    />
                    <div>
                      <DateField
                        id={fieldId(`${path}.end`)}
                        label="End"
                        value={present ? "" : role.end}
                        disabled={present}
                        invalid={!!err(`${path}.end`)}
                        onChange={(v) => edit((d) => void (d[kind][ri].end = v as Role["end"]))}
                      />
                      <Checkbox
                        className="mt-1"
                        label={<span className="text-small font-normal">Present</span>}
                        checked={present}
                        onChange={(e) => edit((d) => void (d[kind][ri].end = (e.target.checked ? "present" : "") as Role["end"]))}
                      />
                    </div>
                  </div>
                  <FieldError>{err(`${path}.start`)}</FieldError>
                  <FieldError>{err(`${path}.end`)}</FieldError>
                </div>
              </div>

              <p className="mt-4 mb-2 text-[14px] font-semibold">Lines</p>
              <ul className="space-y-3">
                {role.bullets.map((b, bi) => {
                  const was = savedText(saved, b.id);
                  return (
                    <li key={b.id} className="rounded-control bg-mint-50 p-3">
                      <div className="mb-2 flex items-center justify-between gap-2">
                        <Chip variant="source">{b.id}</Chip>
                        <IconButton label={`Remove line ${b.id}`} onClick={() => edit((d) => void d[kind][ri].bullets.splice(bi, 1))} />
                      </div>
                      <Textarea
                        aria-label={`Line ${b.id}`}
                        aria-describedby={`checks-${b.id}`}
                        rows={2}
                        className="min-h-0"
                        value={b.text}
                        onChange={(e) => edit((d) => void (d[kind][ri].bullets[bi].text = e.target.value))}
                      />
                      <LineChecks
                        id={b.id}
                        check={b.text.trim() ? checks[b.id] : undefined}
                        insight={was !== undefined ? insights?.lines[b.id] : undefined}
                        edited={was !== b.text}
                      />
                      <div className="mt-2">
                        <ChipInput
                          label={`Tags for ${b.id}`}
                          hideLabel
                          compact
                          value={b.tags}
                          onChange={(tags) => edit((d) => void (d[kind][ri].bullets[bi].tags = tags))}
                          placeholder="Add tags: python, fastapi…"
                        />
                      </div>
                    </li>
                  );
                })}
              </ul>
              <AddButton onClick={() => edit((d) => void d[kind][ri].bullets.push({ id: nextBulletId(d[kind][ri]), text: "", tags: [] }))}>Add line</AddButton>
            </li>
          );
        })}
      </ul>
      <AddButton
        onClick={() =>
          edit((d) => {
            const now = new Date();
            // 6 Dec: a project starts undated. It was given this month and "present", dates the person
            // never chose, and a project needs none (`put_cv` only asks a job for its dates).
            const start = kind === "projects" ? "" : (`${now.getFullYear()}-${pad(now.getMonth() + 1)}` as Role["start"]);
            d[kind].push({ id: nextRoleId(d, kind), title: "", org: "", start, end: kind === "projects" ? "" : "present", bullets: [] });
          })
        }
      >
        {kind === "experience" ? "Add role" : "Add project"}
      </AddButton>
    </>
  );
}
