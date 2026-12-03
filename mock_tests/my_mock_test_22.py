from __future__ import annotations

from pathlib import Path
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent.parent
_sec22_matches = sorted((BASE_DIR / "sections").glob("22-*/src"))
SEC22_SRC = _sec22_matches[0] if _sec22_matches else BASE_DIR / "sections" / "22-graph-engineering" / "src"

for p in (BASE_DIR, SEC22_SRC):
    if p.exists() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

import decide as decide_mod  # noqa: E402
import graph as graph_mod  # noqa: E402


def main() -> None:
    print("第 22 章根目錄（POSIX）：", BASE_DIR.as_posix())

    # 1. 有向圖循環重試直到通過
    def _work(state: dict) -> dict:
        attempts = state.get("attempts", 0) + 1
        return {"attempts": attempts, "ready": attempts >= 2}

    def _check(state: dict) -> dict:
        return {"passed": bool(state.get("ready"))}

    nodes = {"work": _work, "check": _check}
    edges = {
        "work": "check",
        "check": lambda s: graph_mod.END if s.get("passed") else "work",
    }
    res_ok = graph_mod.run_graph(nodes, edges, {"attempts": 0}, start="work", budget=6)
    assert res_ok["ok"] is True
    assert res_ok["state"]["attempts"] == 2
    assert res_ok["trace"] == ["work", "check", "work", "check"]

    # 2. 預算耗盡時安全停止並回傳 ok=False
    res_budget = graph_mod.run_graph(
        {"loop": lambda s: {"n": s.get("n", 0) + 1}},
        {"loop": "loop"},
        {"n": 0},
        start="loop",
        budget=3,
    )
    assert res_budget["ok"] is False
    assert len(res_budget["trace"]) == 3

    # 3. route 雙閾值、棄權帶與低信心度收緊至 ask
    assert decide_mod.route(0.05, 0.90) == "allow"
    assert decide_mod.route(0.95, 0.90) == "deny"
    assert decide_mod.route(0.50, 0.90) == "ask"
    assert decide_mod.route(0.05, 0.20) == "ask"
    assert decide_mod.route(None, 0.90) == "ask"

    print(
        "第 22 章 mock 驗證通過：graph_ok =",
        res_ok["ok"],
        "| trace_len =",
        len(res_ok["trace"]),
        "| budget_ok =",
        res_budget["ok"],
    )


if __name__ == "__main__":
    main()