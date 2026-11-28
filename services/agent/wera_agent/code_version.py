"""Which code this agent process is running (23 Nov, SET-08): the dev handshake with the web app.

`pnpm dev` runs the web app and this service side by side. Next.js reloads its code the moment a
file changes; this process doesn't, so after an edit the web app can offer a button whose route the
running agent has never heard of. Seen live on 23 Nov: "Read the best 10" answered "that job doesn't
exist" for an hour, because the agent had started before its route was written and the request fell
through to `/jobs/{id}/read` with the id "previews".

So the agent fingerprints its own source when it starts — every `wera_agent/**/*.py`, by path,
modification time (ns) and size — and `GET /healthz` says it. The web server works out the same
fingerprint over the same files (`apps/web/lib/server/codeVersion.ts`, the same recipe, byte for
byte) and shows a banner when the two differ. Nothing is read from the files, only their metadata.
"""

import hashlib
import os
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent


def code_version(root: Path = PACKAGE) -> str:
    """sha256 over the sorted lines `relative/path.py:mtime_ns:size`, joined by newlines; 16 hex."""
    entries: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != "__pycache__" and not d.startswith(".")]
        for name in filenames:
            if not name.endswith(".py"):
                continue
            path = Path(dirpath) / name
            try:
                st = path.stat()
            except OSError:
                continue  # removed while walking
            entries.append(f"{path.relative_to(root).as_posix()}:{st.st_mtime_ns}:{st.st_size}")
    entries.sort()
    return hashlib.sha256("\n".join(entries).encode()).hexdigest()[:16]
