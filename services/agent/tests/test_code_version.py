"""SET-08 (23 Nov): the dev handshake. The agent says which source it started with, and the web app
works out the same fingerprint (`apps/web/lib/server/codeVersion.ts`) to warn when they differ."""

import os
from pathlib import Path

from wera_agent.code_version import code_version

STAMP_NS = 1_700_000_000 * 10**9


def tree(root: Path) -> Path:
    """The same tree and stamps as `apps/web/lib/devVersion.test.ts`."""
    (root / "api").mkdir()
    (root / "__pycache__").mkdir()
    for name, text in [
        ("__init__.py", ""),
        ("main.py", "print('hi')\n"),
        ("api/routes.py", "x = 1\n"),
        ("notes.txt", "not python"),
        ("__pycache__/main.cpython-312.pyc", "bytecode"),
    ]:
        (root / name).write_text(text)
        os.utime(root / name, ns=(STAMP_NS, STAMP_NS))
    return root


def test_the_recipe_is_the_web_apps(tmp_path):
    # The web app's test asserts the same value for the same files: change one, change both.
    assert code_version(tree(tmp_path)) == "42e4fc38a87f4592"


def test_an_edit_moves_it_and_bytecode_doesnt(tmp_path):
    root = tree(tmp_path)
    before = code_version(root)
    (root / "__pycache__" / "routes.cpython-312.pyc").write_text("more bytecode")
    (root / "README.md").write_text("docs")
    assert code_version(root) == before
    (root / "api" / "routes.py").write_text("x = 2  # edited\n")
    assert code_version(root) != before


def test_healthz_says_the_version_it_started_with(client, monkeypatch):
    """Matching: what the files say now. Mismatched: files edited after the start don't move what
    the running agent reports — which is what the web app's fingerprint of them is compared with."""
    from wera_agent import main

    got = client.get("/healthz", headers={"Authorization": ""}).json()
    assert got["codeVersion"] == code_version()
    monkeypatch.setattr(main, "code_version", lambda: "edited-since")  # the files, as an edit leaves them
    assert client.get("/healthz").json()["codeVersion"] == got["codeVersion"] != main.code_version()
