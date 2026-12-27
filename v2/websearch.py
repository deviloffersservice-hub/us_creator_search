"""ddgs searches with a hard time limit.

ddgs has a timeout, but then still waits for its own threads to finish, so one stuck connection blocks
it forever: on 26 Dec 2026 two India runs sat in one search until GitHub cancelled them after 2 hours.
A stuck thread can't be stopped, a process can, so each search runs in a child process.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

LIMIT_SECONDS = 60  # a normal search takes a few seconds, a slow "auto" one up to about 30


class DDGS:
    """Stands in for ddgs.DDGS (text search only). Raises RuntimeError with ddgs's own message."""

    command = [sys.executable, "-m", "v2.websearch"]

    def text(self, query: str, **options) -> list[dict]:
        try:
            r = subprocess.run(self.command, input=json.dumps([query, options]), capture_output=True, text=True,
                               timeout=LIMIT_SECONDS, cwd=Path(__file__).resolve().parent.parent)
        except subprocess.TimeoutExpired:  # run() has already killed the child
            raise RuntimeError(f"search timed out after {LIMIT_SECONDS}s") from None
        if r.returncode:
            raise RuntimeError((r.stderr.strip().splitlines() or ["search process failed"])[-1])
        answer = json.loads(r.stdout)
        if "error" in answer:
            raise RuntimeError(answer["error"])
        return answer["results"]


def main():
    query, options = json.load(sys.stdin)
    try:
        from ddgs import DDGS as Real
        answer = {"results": Real().text(query, **options)}
    except Exception as e:  # ddgs raises its own types for blocks, timeouts and empty results
        answer = {"error": str(e) or type(e).__name__}
    print(json.dumps(answer))


if __name__ == "__main__":
    main()
