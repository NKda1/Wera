"""6 Dec: the master cover letter — the person's own letter, which every pack's letter is adapted from.

Optional and recommended. Kept as its body paragraphs only (no date, addresses, greeting, sign-off
or contact details: those are taken off in code when it's read), each with a stable id `ml-01`…
so a pack's letter can cite it the way it cites CV lines, and the guards treat it as backing.
"""

from .base import Model
from .cv import Bullet


class MasterLetter(Model):
    paragraphs: list[Bullet]
    version: int
    saved_at: str


class MasterLetterIn(Model):
    """`PUT /letter/master`: the paragraphs to keep, as the person checked them."""

    paragraphs: list[Bullet]


class MasterLetterParseIn(Model):
    """`POST /letter/master/parse`: a letter's text, from an upload or pasted."""

    text: str
