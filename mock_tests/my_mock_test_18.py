from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import threading
import time

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent.parent
_sec16_matches = sorted((BASE_DIR / "sections").glob("16-*/src"))
_sec17_matches = sorted((BASE_DIR / "sections").glob("17-*/src"))
_sec18_matches = sorted((BASE_DIR / "sections").glob("18-*/src"))
SEC16_SRC = _sec16_matches[0] if _sec16_matches else BASE_DIR / "sections" / "16-coordination" / "src"
SEC17_SRC = _sec17_matches[0] if _sec17_matches else BASE_DIR / "sections" / "17-protocols" / "src"
SEC18_SRC = _sec18_matches[0] if _sec18_matches else BASE_DIR / "sections" / "18-autonomy" / "src"

for p in (BASE_DIR, SEC16_SRC, SEC17_SRC, SEC18_SRC):
    if p.exists() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

import autonomy as auto_mod  # noqa: E402
import mailbox as mb  # noqa: E402
import protocols as proto_mod  # noqa: E402
import tasks as tasks_mod  # noqa: E402


def main() -> None:
    print("第 18 章根目錄（POSIX）：", BASE_DIR.as_posix())

    # 1. 獨立驗證阻塞任務拒絕認領與 claim_next 行為
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as check_dir:
        check_store = tasks_mod.TaskStore((Path(check_dir) / "tasks").as_posix())
        c1 = check_store.create("Pre-check 1")
        c2 = check_store.create("Pre-check 2 (blocked)", blocked_by=[c1["id"]])

        blocked_res = check_store.claim(c2["id"], "worker-1")
        assert blocked_res["ok"] is False and blocked_res["reason"] == "blocked"
        assert auto_mod.claim_next(check_store, "worker-1")["id"] == c1["id"]
        assert auto_mod.claim_next(check_store, "worker-1") is None

    # 2. 驗證 run_teammate 依序認領並完成相依任務，最後透過關機交握結束
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        base = Path(tmp_dir)
        team = mb.Team((base / "team").as_posix(), ["lead", "worker-1"])
        store = tasks_mod.TaskStore((base / "tasks").as_posix())
        lead_proto = proto_mod.Protocol(team, "lead")

        t1 = store.create("Step 1")
        t2 = store.create("Step 2 (blocked)", blocked_by=[t1["id"]])

        done_ids: list[int] = []
        result_holder: dict[str, str] = {}

        def _work(_prompt, claimed):
            done_ids.append(claimed["id"])
            store.update(claimed["id"], status="completed")

        def _runner() -> None:
            result_holder["status"] = auto_mod.run_teammate(
                team,
                store,
                "worker-1",
                "lead",
                _work,
            )

        thread = threading.Thread(target=_runner, daemon=True)
        thread.start()

        deadline = time.time() + 3.0
        while time.time() < deadline and len(done_ids) < 2:
            time.sleep(0.02)

        assert done_ids == [t1["id"], t2["id"]]

        lead_proto.request("worker-1", "shutdown_request", reason="all tasks finished")
        thread.join(timeout=2.0)
        assert result_holder.get("status") == "shutdown"

        print("第 18 章 mock 驗證通過：done_ids =", done_ids, "| shutdown_status =", result_holder["status"])


if __name__ == "__main__":
    main()