from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent.parent
_sec15_matches = sorted((BASE_DIR / "sections").glob("15-*/src"))
SEC15_SRC = _sec15_matches[0] if _sec15_matches else BASE_DIR / "sections" / "15-worktree-isolation" / "src"

for p in (BASE_DIR, SEC15_SRC):
    if p.exists() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

import worktree as wt_mod  # noqa: E402


def init_temp_git_repo(repo_dir: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo_dir, check=True, capture_output=True)
    readme = repo_dir / "README.md"
    readme.write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_dir, check=True, capture_output=True)


def main() -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
        repo = Path(tmp_dir) / "repo"
        repo.mkdir(parents=True, exist_ok=True)
        init_temp_git_repo(repo)
        repo_posix = repo.as_posix()

        # 1. 驗證非法 slug 會被拒絕
        for bad_slug in ["../escape", "bad/slug", "bad slug"]:
            try:
                wt_mod.create(repo_posix, bad_slug)
                raise AssertionError(f"預期拒絕非法 slug: {bad_slug}")
            except ValueError as exc:
                print(f"成功拒絕非法 slug '{bad_slug}'：{exc}")

        # 2. 建立乾淨工作樹並移除
        clean_wt = Path(wt_mod.create(repo_posix, "clean-worker"))
        with wt_mod.cwd_override(clean_wt.as_posix()):
            print("乾淨工作樹綁定 cwd：", Path(wt_mod.get_cwd()).as_posix())
        removed_clean = wt_mod.remove(repo_posix, "clean-worker")
        print("乾淨工作樹移除結果：", removed_clean, "| 目錄仍存在：", clean_wt.exists())

        # 3. 建立髒工作樹（寫入檔案不提交）並驗證預設不會被移除
        dirty_wt = Path(wt_mod.create(repo_posix, "dirty-worker"))
        with wt_mod.cwd_override(dirty_wt.as_posix()):
            active_cwd = Path(wt_mod.get_cwd())
            (active_cwd / "note.txt").write_text("agent draft\n", encoding="utf-8")
        removed_dirty = wt_mod.remove(repo_posix, "dirty-worker")
        print("髒工作樹預設移除結果：", removed_dirty, "| 保留供檢視：", dirty_wt.exists())

        # 4. 強制移除髒工作樹
        forced_dirty = wt_mod.remove(repo_posix, "dirty-worker", force=True)
        print("force=True 移除髒工作樹結果：", forced_dirty, "| 目錄仍存在：", dirty_wt.exists())


if __name__ == "__main__":
    main()