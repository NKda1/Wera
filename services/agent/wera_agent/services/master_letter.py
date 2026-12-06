"""The master cover letter (6 Dec): reading one, and keeping it per account.

The person's own letter, uploaded or pasted. Every pack's letter is then adapted from it
(`nodes.letter_adapt`), so it sounds like them rather than like a template. Optional and
recommended: with none saved, letters are written from the CV alone, as before.

Read in code, never by a model. A letter has a body and its furniture — the date, two address
blocks, "Dear …", "Kind regards" and the name, often an email and a phone number under it — and
only the body is the person's voice. The furniture is taken off here: the greeting and sign-off
are WERA's to write for each job (LTR-05), and contact details never reach a prompt (PRIV-01).
What is left is kept as paragraphs with ids `ml-01`…, so a pack's letter can cite the paragraph
it draws on as it cites a CV line, and the guard can hold it to that paragraph.
"""

import re

from sqlalchemy.orm import Session

from ..clock import iso
from ..db.models import MasterLetterRow
from ..db.session import owned
from ..errors import ApiError
from ..pii import EMAIL, PHONE, scrub_contacts
from ..schemas.cv import Bullet
from ..schemas.letter import MasterLetter

NO_MASTER_LETTER = "NO_MASTER_LETTER"
TOO_SHORT = "LETTER_TOO_SHORT"

# Under this, once the furniture is off, there is no voice to learn: a line or two, or a file
# that was mostly a header. A real letter's body is 900–2,000 characters.
MIN_BODY_CHARS = 300
# Past this it is not one letter, and every pack's prompt carries it: two pages is plenty.
MAX_BODY_CHARS = 6000
MAX_PARAGRAPHS = 12
# One block with no breaks at all (a PDF that lost them) is split into paragraphs about this long.
SPLIT_AT_CHARS = 700

_TOO_SHORT_MESSAGE = (
    "There isn't enough letter here to learn your voice from once the greeting, sign-off and contact "
    "details are taken off. Paste the whole letter, or upload it as a PDF, DOCX or text file."
)

_MONTHS = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
# A line that is a date and nothing much else: "6 December 2026", "December 6th, 2026",
# "06/12/2026", "2026-12-06", "Date: 6 Dec 2026".
_DATE_LINE = re.compile(
    rf"^(?:date[:\s]+)?(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s+)?(?:"
    rf"\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTHS},?\s+\d{{4}}"
    rf"|{_MONTHS}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}"
    rf"|\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{2,4}}"
    rf"|\d{{4}}-\d{{2}}-\d{{2}}"
    rf")\.?$",
    re.I,
)
_URL = re.compile(r"https?://|www\.|\b[\w-]+\.(?:com|org|net|io|co|dev|me|uk|ai)(?:/\S*)?\b|linkedin|github\.com", re.I)
_GREETING = re.compile(r"^(?:dear|to whom it may concern|hi|hello|good (?:morning|afternoon))\b", re.I)
# A sign-off on a line of its own. "Thank you for your consideration" only counts when nothing
# else signs off after it: followed by "Kind regards" it is the body's last sentence, and theirs.
_SIGNOFF = re.compile(
    r"^(?:(?:with\s+)?(?:kind(?:est)?|best|warm(?:est)?|many)\s+(?:regards|wishes|thanks)|regards|"
    r"yours\s+(?:sincerely|faithfully|truly)|sincerely(?:\s+yours)?|respectfully(?:\s+yours)?|"
    r"with\s+thanks|thanks(?:\s+again)?|cheers|all the best)[,.!]?$",
    re.I,
)
_THANKS = re.compile(r"^thank you (?:(?:again )?for your (?:time(?: and consideration)?|consideration))[,.!]?$", re.I)
# A sign-off run into the end of the last paragraph: "…hearing from you. Kind regards, Jane Doe".
_TRAILING_SIGNOFF = re.compile(
    r"(?<=[.!?])\s+(?:(?:kind(?:est)?|best|warm(?:est)?)\s+regards|yours\s+(?:sincerely|faithfully)|sincerely)\b[,.]?(?:\s+\S+){0,4}\s*$",
    re.I,
)
_SUBJECT = re.compile(r"^(?:re|subject|ref)\s*:", re.I)
_SENTENCE_END = re.compile(r"[.!?:\"”’)]$")
_SENTENCES = re.compile(r"(?<=[.!?])\s+(?=[A-Z“\"])")


def _contact_line(line: str) -> bool:
    """A line with an email, a phone number or a link in it: a header's or a footer's, never the body's."""
    scrubbed = scrub_contacts(line)
    return EMAIL in scrubbed or PHONE in scrubbed or bool(_URL.search(line))


def _blocks(text: str) -> list[list[str]]:
    """The text as blocks of lines. A blank line ends a block; with none at all (a PDF that lost
    them), a line that ends a sentence and falls short of the measure ends one, as a paragraph's
    last line does."""
    lines = [" ".join(line.split()) for line in text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").split("\n")]
    if any(not line for line in lines[1:-1]) and any(lines):
        out: list[list[str]] = [[]]
        for line in lines:
            if line:
                out[-1].append(line)
            elif out[-1]:
                out.append([])
        return [b for b in out if b]
    lines = [line for line in lines if line]
    measure = max((len(line) for line in lines), default=0)
    out = [[]]
    for line in lines:
        out[-1].append(line)
        if _SENTENCE_END.search(line) and len(line) < 0.85 * measure:
            out.append([])
    return [b for b in out if b]


def _is_header_block(block: list[str]) -> bool:
    """An address, a name or a date above the greeting: short lines, none of them a sentence."""
    return all(len(line) <= 60 and not re.search(r"[.!?]$", line) or _DATE_LINE.match(line) for line in block)


def _split_long(text: str) -> list[str]:
    """A paragraph far longer than any paragraph is, in sentence-whole pieces."""
    if len(text) <= SPLIT_AT_CHARS * 1.6:
        return [text]
    pieces: list[str] = [""]
    for sentence in _SENTENCES.split(text):
        if pieces[-1] and len(pieces[-1]) + len(sentence) > SPLIT_AT_CHARS:
            pieces.append("")
        pieces[-1] = f"{pieces[-1]} {sentence}".strip()
    return [p for p in pieces if p]


def _clip(paragraphs: list[str]) -> list[str]:
    """At most `MAX_BODY_CHARS` in at most `MAX_PARAGRAPHS`, cut between sentences."""
    out: list[str] = []
    left = MAX_BODY_CHARS
    for p in paragraphs[:MAX_PARAGRAPHS]:
        if len(p) <= left:
            out.append(p)
            left -= len(p)
            continue
        kept = ""
        for sentence in _SENTENCES.split(p):
            if len(kept) + len(sentence) + 1 > left:
                break
            kept = f"{kept} {sentence}".strip()
        if kept:
            out.append(kept)
        break
    return out


def body_paragraphs(text: str) -> list[str]:
    """The letter's body, paragraph by paragraph, with its furniture taken off (see the module)."""
    blocks = _blocks(text)
    flat = [(b, i) for b, block in enumerate(blocks) for i in range(len(block))]

    # Everything above the greeting is the header; the greeting's own line goes with it, keeping
    # whatever follows the comma on the same line ("Dear Ms Rae, I lead…").
    start = next(((b, i) for b, i in flat if _GREETING.match(blocks[b][i]) and len(blocks[b][i]) <= 300), None)
    if start is not None:
        b, i = start
        line = blocks[b][i]
        rest = re.split(r"[,:]\s*", line, maxsplit=1)[1] if re.search(r"[,:]", line[:80]) else ""
        blocks = [[*([rest] if rest else []), *blocks[b][i + 1 :]], *blocks[b + 1 :]]
    else:
        while blocks and _is_header_block(blocks[0]):
            blocks.pop(0)

    # Everything from the sign-off down: the name, a title, contact lines.
    flat = [(b, i) for b, block in enumerate(blocks) for i in range(len(block))]
    end = next(((b, i) for b, i in flat if _SIGNOFF.match(blocks[b][i])), None)
    if end is None:
        thanks = [(b, i) for b, i in flat if _THANKS.match(blocks[b][i])]
        end = thanks[-1] if thanks else None
    if end is not None:
        b, i = end
        blocks = [*blocks[:b], blocks[b][:i]]

    paragraphs: list[str] = []
    for block in blocks:
        kept = [line for line in block if not (_contact_line(line) or _DATE_LINE.match(line) or _SUBJECT.match(line))]
        if text_ := " ".join(kept).strip():
            paragraphs.append(text_)
    if paragraphs:
        paragraphs[-1] = _TRAILING_SIGNOFF.sub("", paragraphs[-1]).strip()
    return _clip([piece for p in paragraphs if p for piece in _split_long(p)])


def _numbered(texts: list[str]) -> list[Bullet]:
    return [Bullet(id=f"ml-{n:02d}", text=t, tags=[]) for n, t in enumerate(texts, 1)]


def _checked(texts: list[str]) -> list[str]:
    if sum(len(t) for t in texts) < MIN_BODY_CHARS:
        raise ApiError(422, TOO_SHORT, _TOO_SHORT_MESSAGE)
    return texts


def parse(text: str) -> list[Bullet]:
    """`POST /letter/master/parse`: the letter's body paragraphs, numbered `ml-01`…. Saves nothing."""
    if not text.strip():
        raise ApiError(422, "VALIDATION", "Choose a file, or paste your cover letter's text.")
    return _numbered(_checked(body_paragraphs(text)))


def _tidy(text: str) -> str:
    """A paragraph as saved: one line, and any contact detail typed into it taken out."""
    scrubbed = scrub_contacts(" ".join(text.split()))
    return " ".join(scrubbed.replace(EMAIL, "").replace(PHONE, "").split())


def load(session: Session) -> MasterLetter | None:
    """The account's master letter, or None when it has none."""
    row = owned(session, MasterLetterRow)
    return None if row is None else MasterLetter.model_validate(row.data)


def get(session: Session) -> MasterLetter:
    """`GET /letter/master`: the letter, or `404 NO_MASTER_LETTER`, which the web app reads as "none yet"
    (as `GET /persona` answers `NOT_ANSWERED`)."""
    letter = load(session)
    if letter is None:
        raise ApiError(404, NO_MASTER_LETTER, "No master cover letter has been saved for this account.")
    return letter


def proposal(session: Session, text: str) -> MasterLetter:
    """The parsed letter in the shape it is saved in, unsaved: `savedAt` is empty, and `version`
    is the saved one's (0 with none), so the page can say what saving it replaces."""
    saved = load(session)
    return MasterLetter(paragraphs=parse(text), version=saved.version if saved else 0, saved_at="")


def save(session: Session, paragraphs: list[Bullet], now: int) -> MasterLetter:
    """`PUT /letter/master`: replace the letter with these paragraphs, as the person checked them.

    Numbered again in order — a removed paragraph leaves no gap — and held to the same limits as
    an upload. The version goes up on every save.
    """
    texts = _clip([t for p in paragraphs if (t := _tidy(p.text))])
    _checked(texts)
    before = load(session)
    at = iso(now)
    saved = MasterLetter(paragraphs=_numbered(texts), version=(before.version if before else 0) + 1, saved_at=at)
    data = saved.model_dump(mode="json")
    row = owned(session, MasterLetterRow)
    if row is None:
        session.add(MasterLetterRow(data=data, saved_at=at))
    else:
        row.data, row.saved_at = data, at
    return saved


def delete(session: Session) -> None:
    """`DELETE /letter/master`: letters go back to being written from the CV alone."""
    row = owned(session, MasterLetterRow)
    if row is not None:
        session.delete(row)
