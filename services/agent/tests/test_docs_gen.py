"""M39: the wiki's generated reference pages (`wera docs generate`)."""

import argparse

from pydantic import BaseModel

from wera_agent import docs_gen
from wera_agent.cli import build_parser, main
from wera_agent.config import WeraConfig


def _progs(parser: argparse.ArgumentParser) -> list[str]:
    return [prog for prog, _, _ in docs_gen._commands(parser)]


def test_build_parser_is_the_parser_main_uses():
    args = build_parser().parse_args(["crawl", "once", "--limit", "3", "--embed"])
    assert (args.cmd, args.crawl_cmd, args.limit, args.embed) == ("crawl", "once", 3, True)
    args = build_parser().parse_args(["docs", "generate", "--check"])
    assert (args.cmd, args.docs_cmd, args.check) == ("docs", "generate", True)


def test_cli_reference_names_every_command_and_argument():
    parser = build_parser()
    page = docs_gen.cli_reference(parser)
    progs = _progs(parser)
    assert "wera crawl once" in progs and "wera match compare" in progs and "wera docs generate" in progs
    for prog in progs[1:]:
        assert f"## `{prog}`" in page, prog
    assert "| `--limit N` | at most N boards (int) |" in page
    # A doubled percent sign in help text is shown as one.
    assert "at least 80% (SPEC" in page and "80%%" not in page
    # Choices are listed.
    assert "`legacy`, `shadow`, `corpus`, `default`" in page


def test_config_reference_covers_every_field_with_its_notes():
    page = docs_gen.config_reference()
    for key in WeraConfig.model_fields:
        assert f"`{key}`" in page or f"`{key}.<name>`" in page, key
    assert "## `crawler`" in page and "### `crawler.refresh`" in page and "## `feeds.<name>`" in page
    # A comment beside a field becomes its note, and the shipped value sits beside the default.
    assert "Jobs scored at once (`intake.judge`); 1 on SQLite whatever this says." in page
    row = next(line for line in page.splitlines() if line.startswith("| `weekly_budget_usd` |"))
    assert "| `5` |" in row and "| `1.5` |" in row
    # The matcher's modes come from its Literal type.
    assert '"legacy" or "shadow" or "corpus"' in page


def test_comments_are_read_from_the_class_source():
    class Sample(BaseModel):
        # Above the field,
        # on two lines.
        a: int = 1  # and beside it
        b: int = 2  # noqa: E501
        c: int = 3

    notes = docs_gen._comments(Sample)
    assert notes == {"a": "Above the field, on two lines. and beside it"}


def test_output_is_deterministic():
    assert docs_gen.build() == docs_gen.build()


def test_check_fails_until_written(tmp_path, capsys):
    assert docs_gen.generate(check=True, target=tmp_path) == 1
    assert "Stale wiki pages" in capsys.readouterr().err
    assert docs_gen.generate(target=tmp_path) == 0
    assert docs_gen.generate(check=True, target=tmp_path) == 0
    (tmp_path / docs_gen.CONFIG_PAGE).write_text("edited by hand\n", encoding="utf-8")
    assert docs_gen.generate(check=True, target=tmp_path) == 1


def test_docs_generate_check_through_the_cli(tmp_path, monkeypatch):
    monkeypatch.setattr(docs_gen, "WIKI_DIR", tmp_path)
    monkeypatch.setattr(docs_gen.generate, "__defaults__", (False, tmp_path))
    assert main(["docs", "generate", "--check"]) == 1
    assert main(["docs", "generate"]) == 0
    assert main(["docs", "generate", "--check"]) == 0
