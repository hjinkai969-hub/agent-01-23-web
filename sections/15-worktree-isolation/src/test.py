"""Section 15 offline checks: slug validation rejects traversal, a real git
worktree is created and torn down, the clean/dirty gate keeps work, and two
threads each bound to their own worktree never clobber each other. Uses real git
in a temp repo. No key, no network.

    python sections/15-worktree-isolation/src/test.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import worktree


def _init_repo(root: str | Path) -> None:
    def g(*a: str) -> None:
        subprocess.run(["git", *a], cwd=root, check=True, capture_output=True)

    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@t")
    g("config", "user.name", "t")
    (Path(root) / "config.py").write_text("shared = 1\n", encoding="utf-8")
    g("add", ".")
    g("commit", "-q", "-m", "init")


def _write_in_cwd(path: str | Path, name: str, body: str) -> None:
    # honors the bound cwd like a real tool would (subprocess cwd=get_cwd())
    with worktree.cwd_override(path):
        bound_cwd = worktree.get_cwd()
        assert bound_cwd is not None, "worktree.get_cwd() should be bound inside cwd_override"
        code = (
            "from pathlib import Path; import sys; "
            "Path(sys.argv[1]).write_text(sys.argv[2], encoding='utf-8')"
        )
        subprocess.run(
            [sys.executable, "-c", code, name, body],
            cwd=bound_cwd,
            check=True,
        )


def test() -> None:
    # slug validation runs at the boundary, before any git command
    for bad in (".", "..", "../target", "a/b", "", "x;rm"):
        try:
            worktree.validate_slug(bad)
            assert False, bad
        except ValueError:
            pass
    assert worktree.validate_slug("agent-1") == "agent-1"

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        _init_repo(d)

        # two units of work, each its own worktree on its own branch
        a = Path(worktree.create(d, "agent-a"))
        b = Path(worktree.create(d, "agent-b"))
        assert a.exists() and b.exists() and a != b

        # run them concurrently: each thread binds its own cwd via the contextvar,
        # so a global chdir is never needed and the writes cannot collide
        ts = [
            threading.Thread(target=_write_in_cwd, args=(a, "config.py", "A")),
            threading.Thread(target=_write_in_cwd, args=(b, "config.py", "B")),
        ]
        for t in ts:
            t.start()
        for t in ts:
            t.join()

        actual_a = (a / "config.py").read_text(encoding="utf-8")
        actual_b = (b / "config.py").read_text(encoding="utf-8")
        print("worktree a:", a.as_posix(), "| actual repr:", repr(actual_a))
        print("worktree b:", b.as_posix(), "| actual repr:", repr(actual_b))

        assert actual_a == "A"  # each worktree kept its own edit
        assert actual_b == "B"
        assert (Path(d) / "config.py").read_text(encoding="utf-8") == "shared = 1\n"  # main tree untouched

        # the change gate: a dirty worktree is kept for review, a clean one is removed
        assert worktree.changes(a) > 0
        assert worktree.remove(d, "agent-a") is False  # refused: would lose the edit
        assert a.exists()
        assert worktree.remove(d, "agent-a", force=True) is True  # explicit discard removes it
        assert not a.exists()

        clean = Path(worktree.create(d, "agent-clean"))
        assert worktree.changes(clean) == 0
        assert worktree.remove(d, "agent-clean") is True  # nothing written, auto-removed
        assert not clean.exists()

    print("15 worktree isolation: ok")


if __name__ == "__main__":
    test()