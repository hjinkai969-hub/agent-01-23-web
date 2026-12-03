from __future__ import annotations

from pathlib import Path
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent.parent
_sec20_matches = sorted((BASE_DIR / "sections").glob("20-*/src"))
SEC20_SRC = _sec20_matches[0] if _sec20_matches else BASE_DIR / "sections" / "20-observability" / "src"

for p in (BASE_DIR, SEC20_SRC):
    if p.exists() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

import telemetry as tel_mod  # noqa: E402


def main() -> None:
    print("第 20 章根目錄（POSIX）：", BASE_DIR.as_posix())

    delivered: list[tuple[str, dict]] = []
    tel = tel_mod.Telemetry()

    # 掛載 sink 前先緩衝事件
    tel.emit("step_start", duration_ms=12, secret_path="C:/secret/token.txt")
    assert len(delivered) == 0

    def _broken_sink(_name, _meta):
        raise RuntimeError("boom sink")

    def _good_sink(name, meta):
        delivered.append((name, meta))

    # attach 會排空當下緩衝區；再多發一筆事件驗證後續投遞與洗淨
    tel.attach(_broken_sink)
    tel.attach(_good_sink)
    tel.emit("step_end", ok=True, raw_prompt="do not leak")

    assert len(delivered) == 1
    event_name, clean_meta = delivered[0]
    assert event_name == "step_end"
    assert "secret_path" not in clean_meta
    assert "raw_prompt" not in clean_meta
    assert clean_meta.get("ok") is True

    cost = tel_mod.CostTracker()
    total_usd = cost.add("claude-sonnet-4-6", 1000, 500)
    expected_usd = 1000 * 3e-6 + 500 * 15e-6
    assert abs(total_usd - expected_usd) < 1e-12

    tasks = [
        ("ping", lambda out: out == "pong:ping"),
        ("health", lambda out: out == "pong:health"),
    ]
    good_res = tel_mod.run_eval(lambda inp: f"pong:{inp}", tasks)
    regressed_res = tel_mod.run_eval(lambda _inp: "error", tasks)

    assert good_res["passed"] == 2 and good_res["total"] == 2
    assert good_res["rate"] == 1.0
    assert regressed_res["rate"] == 0.0
    assert good_res["rate"] > regressed_res["rate"]

    print(
        "第 20 章 mock 驗證通過：events =",
        len(delivered),
        "| cost_usd =",
        total_usd,
        "| good_rate =",
        good_res["rate"],
        "| regressed_rate =",
        regressed_res["rate"],
    )


if __name__ == "__main__":
    main()