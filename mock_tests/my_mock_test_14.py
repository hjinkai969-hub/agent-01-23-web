from __future__ import annotations

import sys
import tempfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent.parent
SEC14_SRC = BASE_DIR / "sections" / "14-scheduling" / "src"

for p in (BASE_DIR, SEC14_SRC):
    if p.exists() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

import scheduler as sched_mod  # noqa: E402


def main() -> None:
    now = {"t": 100.0}

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        store_path = (Path(tmp_dir) / "schedules.json").as_posix()
        sched = sched_mod.Scheduler(clock=lambda: now["t"], path=store_path)

        sched.create("執行一次性彙整", due=105.0, every=None, channel="console", durable=True)
        sched.create("檢查來源是否有異動", due=105.0, every=10.0, channel="console", durable=True)

        sched.tick()
        print("t=100 排空數量：", len(sched.drain()))

        now["t"] = 105.0
        sched.tick()
        fired_105 = sched.drain()
        print("t=105 觸發筆數：", len(fired_105), "| 內容：", fired_105)

        reloaded = sched_mod.Scheduler(clock=lambda: now["t"], path=store_path)
        now["t"] = 115.0
        reloaded.tick()
        fired_115 = reloaded.drain()
        print("t=115 重載後週期觸發：", fired_115)

        delivered_log: list[str] = []
        channels = {"console": lambda msg: delivered_log.append(msg)}

        for item in fired_115:
            sample_reply = "[SILENT] 無新事件" if "檢查來源" in item["prompt"] else f"完成：{item['prompt']}"
            sent = sched_mod.deliver(channels, item, sample_reply)
            print(f"deliver 結果={sent} | reply={sample_reply}")

        print("實際送出到頻道的訊息：", delivered_log)


if __name__ == "__main__":
    main()
