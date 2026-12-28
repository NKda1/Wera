"""20 Dec (Phase 2, Task 1): the keyword list is capped in the schema the model is sent.

Without a ceiling gemini-2.5-flash-lite listed 41–95 terms and ran past its token budget: 23.8% of
`keywords.extract` calls failed. The probe (20 Dec, 12 ads each) found 30 the largest cap the provider
accepts — 31, 32 and 33 were refused with a 400 on every ad.
"""

from wera_agent.llm.prompts import template
from wera_agent.schemas.llm_outputs import KEYWORDS_SENT, KeywordList


def kw(i: int) -> dict:
    return {"term": f"Term {i}", "weight": "nice", "category": "hard_skill"}


def test_the_cap_is_the_largest_the_provider_accepts():
    assert KEYWORDS_SENT == 30


def test_schema_declares_max_items():
    assert KeywordList.model_json_schema()["properties"]["keywords"]["maxItems"] == KEYWORDS_SENT


def test_overlong_reply_is_truncated_not_refused():
    # A fallback model without schema enforcement may still send more: keep the first, in order.
    out = KeywordList.model_validate(
        {"keywords": [kw(i) for i in range(40)]}, context={"post": " ".join(f"Term {i}" for i in range(40))}
    )
    assert len(out.keywords) == KEYWORDS_SENT
    assert [k.term for k in out.keywords[:3]] == ["Term 0", "Term 1", "Term 2"]


def test_checkable_terms_come_before_soft_skills_in_the_prompt():
    system = template("keywords.extract").messages[0].prompt.template
    assert "most important first" in system
    assert f"at most {KEYWORDS_SENT}" in system
