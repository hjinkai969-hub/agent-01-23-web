from __future__ import annotations

from pathlib import Path
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent.parent
_sec21_matches = sorted((BASE_DIR / "sections").glob("21-*/src"))
SEC21_SRC = _sec21_matches[0] if _sec21_matches else BASE_DIR / "sections" / "21-loop-engineering" / "src"

for p in (BASE_DIR, SEC21_SRC):
    if p.exists() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

import verify as verify_mod  # noqa: E402


def main() -> None:
    print("第 21 章根目錄（POSIX）：", BASE_DIR.as_posix())

    # 1. 首次即通過
    res_first_pass = verify_mod.verified_run(
        task="compute 2 + 2",
        worker=lambda prompt: f"answer:{prompt}",
        checker=lambda _task, out: {"passed": "answer:" in out, "reason": "missing prefix"},
        budget=2,
    )
    assert res_first_pass["ok"] is True
    assert len(res_first_pass["attempts"]) == 1

    # 2. 失敗回饋帶入重試後通過
    seen_prompts: list[str] = []

    def _retry_worker(prompt: str) -> str:
        seen_prompts.append(prompt)
        return "v2:4" if "need v2 format" in prompt else "draft:4"

    def _format_checker(_task: str, out: str) -> dict:
        if out.startswith("v2:"):
            return {"passed": True, "reason": "ok"}
        return {"passed": False, "reason": "need v2 format"}

    res_retry_pass = verify_mod.verified_run(
        task="format 4",
        worker=_retry_worker,
        checker=_format_checker,
        budget=3,
    )
    assert res_retry_pass["ok"] is True
    assert len(res_retry_pass["attempts"]) == 2
    assert any("need v2 format" in p for p in seen_prompts[1:])

    # 3. 預算耗盡仍失敗時升級（ok=False）
    res_budget_out = verify_mod.verified_run(
        task="impossible task",
        worker=lambda _prompt: "still wrong",
        checker=lambda _task, _out: {"passed": False, "reason": "always fails"},
        budget=2,
    )
    assert res_budget_out["ok"] is False
    assert res_budget_out["output"] is None
    assert len(res_budget_out["attempts"]) == 2

    print(
        "第 21 章 mock 驗證通過：first_pass_attempts =",
        len(res_first_pass["attempts"]),
        "| retry_pass_attempts =",
        len(res_retry_pass["attempts"]),
        "| budget_exhausted_ok =",
        res_budget_out["ok"],
    )


if __name__ == "__main__":
    main()