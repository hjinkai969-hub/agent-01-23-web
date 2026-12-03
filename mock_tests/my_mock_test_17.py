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
SEC16_SRC = _sec16_matches[0] if _sec16_matches else BASE_DIR / "sections" / "16-coordination" / "src"
SEC17_SRC = _sec17_matches[0] if _sec17_matches else BASE_DIR / "sections" / "17-protocols" / "src"

for p in (BASE_DIR, SEC16_SRC, SEC17_SRC):
    if p.exists() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

import mailbox as mb  # noqa: E402
import protocols as proto_mod  # noqa: E402


def main() -> None:
    print("第 17 章根目錄（POSIX）：", BASE_DIR.as_posix())
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        team = mb.Team(Path(tmp_dir).as_posix(), ["lead", "worker-a"])
        lead_proto = proto_mod.Protocol(team, "lead")

        # 1. 發出 shutdown_request 並測試型別混淆守衛
        rid = lead_proto.request("worker-a", "shutdown_request", reason="task done")
        assert rid == "lead-1"

        # 錯誤回覆型別應被拒絕（回傳 None）
        wrong_msgs = team.drain("worker-a")
        assert len(wrong_msgs) == 1
        team.send("worker-a", "lead", {"type": "plan_approval_response", "request_id": rid, "approved": True})
        mismatch_state = next(
            (lead_proto.resolve(m) for m in team.drain("lead") if isinstance(m["content"], dict)),
            None,
        )
        assert mismatch_state is None
        assert lead_proto.pending[rid]["state"] == proto_mod.PENDING

        # 2. 啟動 run_teammate 背景執行緒並發送關機交握
        result_holder: dict[str, str] = {}

        def _runner() -> None:
            result_holder["status"] = proto_mod.run_teammate(
                team,
                "worker-a",
                "lead",
                lambda _prompt: None,
                poll=0.02,
                max_idle_polls=40,
            )

        t = threading.Thread(target=_runner, daemon=True)
        t.start()
        time.sleep(0.05)

        rid2 = lead_proto.request("worker-a", "shutdown_request", reason="wrap up")
        approved_state = None
        deadline = time.time() + 2.0
        while time.time() < deadline and approved_state is None:
            for m in team.drain("lead"):
                if isinstance(m["content"], dict):
                    st = lead_proto.resolve(m)
                    if st is not None:
                        approved_state = st
            if approved_state is None:
                time.sleep(0.02)

        t.join(timeout=2.0)
        assert approved_state == proto_mod.APPROVED
        assert result_holder.get("status") == "shutdown"

        # 重複回覆應為冪等無操作（維持 APPROVED）
        team.send("worker-a", "lead", {"type": "shutdown_rejected", "request_id": rid2})
        dup_state = next(
            (lead_proto.resolve(m) for m in team.drain("lead") if isinstance(m["content"], dict)),
            None,
        )
        assert dup_state is None
        assert lead_proto.pending[rid2]["state"] == proto_mod.APPROVED

        print("第 17 章 mock 驗證通過：shutdown_status =", result_holder["status"], "| state =", approved_state)


if __name__ == "__main__":
    main()