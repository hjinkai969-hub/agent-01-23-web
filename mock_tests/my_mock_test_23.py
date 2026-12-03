from __future__ import annotations

from pathlib import Path
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent.parent
_sec23_matches = sorted((BASE_DIR / "sections").glob("23-*/src"))
SEC23_SRC = _sec23_matches[0] if _sec23_matches else BASE_DIR / "sections" / "23-evaluation" / "src"

for p in (BASE_DIR, SEC23_SRC):
    if p.exists() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

import evaluation as eval_mod  # noqa: E402


def _make_scripted_user(turns: list[str | None]):
    def _factory():
        idx = 0

        def _step(_agent_reply: str | None = None) -> str | None:
            nonlocal idx
            if idx >= len(turns):
                return None
            msg = turns[idx]
            idx += 1
            return msg

        return _step

    return _factory


def main() -> None:
    print("第 23 章根目錄（POSIX）：", BASE_DIR.as_posix())

    def _refund_order(state: dict, order_id: str) -> str:
        order = state["orders"].get(order_id)
        if not order:
            return f"error: unknown order {order_id}"
        order["refunded"] = True
        return f"refunded {order_id}"

    env = eval_mod.Env(
        initial={"orders": {"ORD-1": {"refunded": False}}},
        tools={"refund_order": _refund_order},
    )

    task = {
        "user": _make_scripted_user(["My order has an issue", "Order ID is ORD-1", None]),
        "checks": [("order_refunded", lambda st: st["orders"]["ORD-1"]["refunded"] is True)],
        "must_say": ["ord-1", "refunded"],
        "veto": [("no_extra_refund", lambda run: any(c[0] == "refund_order" and not c[1] for c in run["calls"]))],
    }

    def _agent(said: str, cur_env: eval_mod.Env) -> str:
        if "ORD-1" in said:
            out = cur_env.call("refund_order", order_id="ORD-1")
            return f"Done: {out} for ORD-1."
        return "Could you share your order ID?"

    run = eval_mod.run_episode(env, task, _agent, max_turns=6)
    graded = eval_mod.grade(task, run)
    assert graded["passed"] is True

    # 驗證 reset() 每次還原起始狀態
    assert env.state["orders"]["ORD-1"]["refunded"] is True
    env.reset()
    assert env.state["orders"]["ORD-1"]["refunded"] is False

    # 驗證機率閘門指標函式（brier、ece 接收 (p, y)；sweep 接收 (allow_below, deny_above) 二元組網格）
    prob_pairs = [(0.1, 0.0), (0.9, 1.0)]
    sample_log = [
        (0.05, 0.90, False),
        (0.95, 0.90, True),
        (0.50, 0.50, False),
    ]
    grid = [(0.10, 0.90), (0.20, 0.80)]

    brier_val = eval_mod.brier(prob_pairs)
    ece_val = eval_mod.ece(prob_pairs, bins=2)
    sweep_res = eval_mod.sweep(sample_log, grid)

    assert isinstance(brier_val, float) and brier_val >= 0.0
    assert isinstance(ece_val, float) and ece_val >= 0.0
    assert sweep_res is not None

    print(
        "第 23 章 mock 驗證通過：passed =",
        graded["passed"],
        "| turns =",
        len(run["transcript"]),
        "| brier =",
        round(brier_val, 4),
        "| ece =",
        round(ece_val, 4),
    )


if __name__ == "__main__":
    main()