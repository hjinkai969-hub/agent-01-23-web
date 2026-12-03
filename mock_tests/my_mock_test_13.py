from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent.parent
SEC13_SRC = BASE_DIR / "sections" / "13-background-execution" / "src"

for p in (BASE_DIR, SEC13_SRC):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import background as bg_mod  # noqa: E402
from tools import Tool  # noqa: E402


def main() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        cwd_posix = Path(tmp_dir).as_posix()

        # 1. 測試背景啟動、完成通知與例外失敗通知
        runtime = bg_mod.Runtime()

        tid_ok = runtime.start(lambda: (time.sleep(0.05), f"done:{cwd_posix}")[1])
        tid_err = runtime.start(lambda: (_ for _ in ()).throw(ValueError("mock boom")))
        time.sleep(0.15)

        messages = [{"role": "user", "content": "請彙整剛剛背景任務的狀態"}]
        bg_mod.drain_into(messages, runtime)
        print("tid_ok:", tid_ok, "| tid_err:", tid_err)
        print("注入後的 user 訊息：\n" + messages[-1]["content"])

        # 2. 測試 backgroundable 包裝器立即回傳任務編號
        def slow_export(args: dict) -> str:
            time.sleep(0.05)
            return f"exported {args.get('target')} under {cwd_posix}"

        export_tool = Tool(
            "initiate_export",
            slow_export,
            description="Start an export job in background.",
            input_schema={"type": "object", "properties": {"target": {"type": "string"}}},
        )
        wrapped = bg_mod.backgroundable(export_tool, runtime)
        receipt = wrapped.run({"target": "report.csv", "run_in_background": True})
        print("背景工具立即回傳：", receipt)
        time.sleep(0.12)

        follow_up = [{"role": "user", "content": "檢查匯出結果"}]
        bg_mod.drain_into(follow_up, runtime)
        print("匯出完成通知：\n" + follow_up[-1]["content"])


if __name__ == "__main__":
    main()