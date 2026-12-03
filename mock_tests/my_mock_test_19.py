from __future__ import annotations

from pathlib import Path
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent.parent
_sec19_matches = sorted((BASE_DIR / "sections").glob("19-*/src"))
SEC19_SRC = _sec19_matches[0] if _sec19_matches else BASE_DIR / "sections" / "19-mcp-plugins-channels" / "src"

for p in (BASE_DIR, SEC19_SRC):
    if p.exists() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

import mcp as mcp_mod  # noqa: E402


class _FakeConn:
    def __init__(self, specs):
        self._specs = specs
        self.calls = []

    def list_tools(self):
        return self._specs

    def call(self, name, args):
        self.calls.append((name, args))
        return {"tool": name, "args": args}


def main() -> None:
    print("第 19 章根目錄（POSIX）：", BASE_DIR.as_posix())

    conn = _FakeConn([
        {
            "name": "search.docs",
            "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "deploy.prod",
            "inputSchema": {"type": "object", "properties": {"env": {"type": "string"}}},
            "annotations": {"readOnlyHint": False, "destructiveHint": True},
        },
    ])

    wrapped = mcp_mod.connect("docs.kb", conn)
    by_name = {t.name: t for t in wrapped}
    assert "mcp__docs_kb__search_docs" in by_name
    assert "mcp__docs_kb__deploy_prod" in by_name
    assert by_name["mcp__docs_kb__search_docs"].is_read_only is True
    assert by_name["mcp__docs_kb__deploy_prod"].is_read_only is False

    res = by_name["mcp__docs_kb__search_docs"].run({"q": "autonomy"})
    assert res == {"tool": "search.docs", "args": {"q": "autonomy"}}

    merged = mcp_mod.merge_servers(
        {
            "plugin": {"kb": {"url": "plugin"}},
            "user": {"kb": {"url": "user", "timeout": 10}, "jira": {"url": "user-jira"}},
        },
        {
            "project": {"kb": {"url": "project"}, "deploy": {"url": "project-deploy"}},
            "local": {"kb": {"url": "local"}},
        },
    )
    assert merged["kb"]["url"] == "local"
    assert "timeout" not in merged["kb"]
    assert merged["jira"]["url"] == "user-jira"
    assert merged["deploy"]["url"] == "project-deploy"

    def _drop_spam(_src, payload):
        return {"drop": True} if "spam" in payload.lower() else None

    def _redact_token(_src, payload):
        return {"rewrite": payload.replace("secret-123", "***")}

    assert mcp_mod.gate_inbound("slack", "buy spam now", gates=[_drop_spam]) is None
    rewritten = mcp_mod.gate_inbound("slack", "token=secret-123", gates=[_drop_spam, _redact_token])
    assert rewritten == '<channel source="slack">token=***</channel>'

    print("第 19 章 mock 驗證通過：wrapped =", list(by_name.keys()), "| merged_kb_url =", merged["kb"]["url"])


if __name__ == "__main__":
    main()