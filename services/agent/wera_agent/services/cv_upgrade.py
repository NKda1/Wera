"""7 Dec (M26): "Upgrade your CV" — a paragraph in the person's own words, written up as CV bullets.

The person writes about experience the CV doesn't show yet: a new role, something left out of a
role, a new project, or something left out of a project. One `cv.upgrade` call (Luna, the summary
tier) turns it into compact bullets for that one role or project and names the skills it shows,
held to the paragraph and the CV in code (`llm_outputs.UpgradeReply`). Nothing is saved: the page
stages the proposal into the editor's draft, the person edits it, and "Update CV" saves it with
everything else as an ordinary edit (`PUT /cv`, CV-08).

A request that can't be written for is refused before any call, so it spends nothing.
"""

from sqlalchemy.orm import Session

from ..domain.dates import ym_bounds
from ..errors import ApiError
from ..llm.gateway import PENDING, structured
from ..llm.prompts import cv_text, skill_groups_text, untrusted, upgrade_target
from ..schemas.cv import MasterCV, Role, UpgradeIn, UpgradeProposal, UpgradeSkill
from ..schemas.llm_outputs import UpgradeReply

TASK = "cv.upgrade"
TEXT_BOUNDS = (40, 3000)


def _model(session: Session) -> str:
    calls = [c for c in session.info.get(PENDING, []) if c.get("task") == TASK and c.get("ok")]
    return str(calls[-1]["model"] if calls else "unknown")[:128]


def _refuse(message: str, fields: dict[str, str] | None = None) -> ApiError:
    return ApiError(422, "VALIDATION", message, fields)


def target(cv: MasterCV, body: UpgradeIn) -> Role:
    """The role or project the bullets are for: the CV's own, for an add; else one built from the
    person's fields, with no id or bullets yet (the page gives it an id when it is staged).

    Refused when an add names no role, or one the CV doesn't have in that list (a project id under
    "Add to a role" too); when a new entry lacks its title or organisation; when a new role lacks
    its start or end (`put_cv` would refuse it the same way); or when it ends before it starts."""
    project = body.kind in ("new_project", "add_to_project")
    noun = "project" if project else "role"
    if body.kind.startswith("add_to_"):
        found = next((r for r in (cv.projects if project else cv.experience) if r.id == body.role_id), None)
        if found is None:
            raise _refuse(f"That {noun} isn't on your CV any more. Pick another one.", {"roleId": f"Pick a {noun} on your CV"})
        return found
    title, org = " ".join((body.title or "").split()), " ".join((body.org or "").split())
    fields: dict[str, str] = {}
    if not title:
        fields["title"] = "Add what you did there" if project else "Add a title"
    if not org:
        fields["org"] = "Add the project's name" if project else "Add an organisation"
    start, end = body.start or "", body.end or ""
    if not project and not start:
        fields["start"] = "Add when it started"
    if not project and not end:
        fields["end"] = "Add when it ended, or tick present"
    first, last = ym_bounds(start), ym_bounds(end, end=True)
    if first and last and last < first:
        fields["end"] = "It can't end before it starts"
    if fields:
        raise _refuse(f"Fill in the new {noun}'s details first.", fields)
    location = " ".join((body.location or "").split()) or None
    return Role(id="new", title=title, org=org, location=location, start=start, end=end, bullets=[])  # type: ignore[arg-type] — checked YearMonth above


def propose(session: Session, cv: MasterCV, body: UpgradeIn) -> UpgradeProposal:
    """`POST /cv/upgrade`: bullets and skills for one role or project, from the person's paragraph.
    Saves nothing. Budget, key and reply errors are the gateway's, as for every task."""
    text = body.text.strip()
    low, high = TEXT_BOUNDS
    if not low <= len(text) <= high:
        raise _refuse(f"Write between {low} and {high:,} characters.", {"text": f"Write between {low} and {high:,} characters"})
    role = target(cv, body)
    is_new = body.kind.startswith("new_")
    reply = structured(
        session,
        TASK,
        UpgradeReply,
        {
            "cv": cv_text(cv),
            "target": upgrade_target(body.kind, role),
            "groups": skill_groups_text(cv),
            "paragraph": untrusted("The applicant's paragraph about this work", text),
        },
        context={
            "cv": cv,
            "text": text,
            "kind": body.kind,
            "existing": [b.text for b in role.bullets],
            "entry": " ".join(filter(None, [role.title, role.org, role.location])) if is_new else "",
        },
    )
    return UpgradeProposal(
        kind=body.kind,
        role_id=None if is_new else role.id,
        bullets=[*([reply.context] if reply.context else []), *reply.bullets],
        skills=[UpgradeSkill(name=s.name, group=s.group) for s in reply.skills],
        model=_model(session),
    )
