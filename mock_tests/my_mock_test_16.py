from __future__ import annotations

from pathlib import Path
import sys
import tempfile

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent.parent
_sec16_matches = sorted((BASE_DIR / "sections").glob("16-*/src"))
SEC16_SRC = _sec16_matches[0] if _sec16_matches else BASE_DIR / "sections" / "16-coordination" / "src"

for p in (BASE_DIR, SEC16_SRC):
    if p.exists() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

import mailbox as mb  # noqa: E402


def main() -> None:
    print("第 16 章根目錄（POSIX）：", BASE_DIR.as_posix())
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        repo_posix = Path(tmp_dir).as_posix()
        formed: dict = {}
        tools_list = mb.team_tools(repo_posix, "lead", formed)
        create_tool = next(t for t in tools_list if t.name == "TeamCreate")
        send_tool = next(t for t in tools_list if t.name == "SendMessage")

        # 未建隊前先發送訊息應回傳提示
        assert "no team yet" in send_tool.run({"to": "worker-a", "message": "hi"})

        # 主導代理建立團隊並廣播
        created_msg = create_tool.run({"members": ["worker-a", "worker-b"]})
        team = formed["team"]
        team.send("lead", "*", "同步任務規格")

        msgs = [{"role": "user", "content": "開始處理指派項目"}]
        drained = mb.fold_inbox(msgs, team, "worker-a")
        assert len(drained) == 1
        assert "<message from='lead'>同步任務規格</message>" in msgs[-1]["content"]

        # 權限冒泡逾時未回覆時應預設拒絕
        approve = mb.bubbling_approver(team, "worker-a", "lead", human=None, timeout=0.05, poll=0.01)
        denied = approve("bash_exec", {"cmd": "rm -rf /tmp/demo"})
        assert denied is False

        print("第 16 章 mock 驗證通過：", created_msg, "| 逾時預設拒絕=", denied)


if __name__ == "__main__":
    main()