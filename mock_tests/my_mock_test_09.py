from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8")

BASE_DIR = Path(__file__).resolve().parent.parent
SECTION_02_SRC = BASE_DIR / "sections" / "02-tool-runtime" / "src"
SECTION_03_SRC = BASE_DIR / "sections" / "03-permission-sandbox" / "src"
SECTION_04_SRC = BASE_DIR / "sections" / "04-hooks" / "src"
SECTION_08_SRC = BASE_DIR / "sections" / "08-context-management" / "src"
SECTION_09_SRC = BASE_DIR / "sections" / "09-memory" / "src"
for p in (
    str(SECTION_02_SRC),
    str(SECTION_03_SRC),
    str(SECTION_04_SRC),
    str(SECTION_08_SRC),
    str(SECTION_09_SRC),
):
    if p not in sys.path:
        sys.path.insert(0, p)

import context as sec08_context  # noqa: E402
from hooks import Hooks  # noqa: E402
import memory as sec09_memory  # noqa: E402
from permissions import BYPASS, decide  # noqa: E402
from tools import Registry, Tool  # noqa: E402


@dataclass
class Block:
    type: str
    id: str = ""
    name: str = ""
    input: dict | None = None
    text: str = ""


@dataclass
class FakeResponse:
    stop_reason: str
    content: list[Block]


@dataclass
class SimSession:
    mode: str = BYPASS
    allow_rules: set[str] = field(default_factory=set)


def final_text(response: FakeResponse) -> str:
    return "".join(b.text for b in response.content if b.type == "text")


def dump_log_handler(tool_input: dict) -> str:
    label = (tool_input or {}).get("label", "chunk")
    lines = (tool_input or {}).get("lines", 250)
    return "\n".join(
        f"{label}-line-{i:04d}: payload-data-for-ch08-ch09-pipeline-check"
        for i in range(lines)
    )


def dispatch_block(
    block: Block, registry: Registry, session: SimSession, hooks: Hooks
) -> dict:
    tool = registry.get(block.name)
    if tool is None:
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "is_error": True,
            "content": f"Error: unknown tool '{block.name}'",
        }

    args = dict(block.input or {})
    blocked, args, msg = hooks.fire_pre(block.name, args)
    if blocked:
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "is_error": True,
            "content": msg or f"{block.name} blocked by PreToolUse hook",
        }

    decision = decide(tool, session.mode, session.allow_rules)
    if decision == "deny":
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "is_error": True,
            "content": f"{block.name} not allowed in {session.mode} mode",
        }

    try:
        output = str(tool.run(args))
        hooks.fire_post(block.name, args, output)
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "content": output,
        }
    except Exception as exc:
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "is_error": True,
            "content": f"Error running tool '{block.name}': {exc}",
        }


def build_store(mem_root: Path, db_path: Path, session_id: str):
    def fake_extractor(_messages: list[dict]) -> list[dict]:
        return [
            {
                "name": "mock-test-style",
                "type": "preference",
                "description": "Offline mock test rules without API keys and cross-platform paths",
                "body": "Always run offline tests locally without API keys and normalize slashes on Windows.",
            }
        ]

    store_cls = getattr(sec09_memory, "Store", None) or getattr(sec09_memory, "MemoryStore")
    return store_cls(
        root=mem_root,
        db=db_path,
        session_id=session_id,
        extractor=fake_extractor,
    )


def fake_summarizer(chunk_messages: list[dict]) -> str:
    return f"[摘要] 已壓縮 {len(chunk_messages)} 則中間訊息，保留首尾與最新工具結果。"


def run_pipeline(
    messages: list[dict],
    model,
    registry: Registry,
    session: SimSession,
    hooks: Hooks,
    store=None,
    summarizer=None,
    max_steps: int = 10,
) -> str:
    # 1. 回合開始前：召回跨會話記憶並注入 <system-reminder>
    if store is not None and messages and isinstance(messages[-1].get("content"), str):
        raw_user_text = messages[-1]["content"]
        recalled = store.recall(raw_user_text)
        if recalled:
            messages[-1]["content"] = (
                f"<system-reminder>\n{recalled}\n</system-reminder>\n\n{raw_user_text}"
            )

    # 2. 迴圈每回合呼叫模型前：執行第 8 章 context.manage() 縮減上下文
    for _ in range(max_steps):
        if hasattr(sec08_context, "manage"):
            messages = sec08_context.manage(messages, summarizer=summarizer)
        response = model(messages)
        messages.append({"role": "assistant", "content": response.content})
        if response.stop_reason != "tool_use":
            # 3. 執行結束：寫入 SQLite 會話日誌並抽取精選記憶
            if store is not None:
                store.write(messages)
            return final_text(response)
        results = [
            dispatch_block(block, registry, session, hooks)
            for block in response.content
            if block.type == "tool_use"
        ]
        messages.append({"role": "user", "content": results})
    raise RuntimeError("hit max_steps without end_turn")


if __name__ == "__main__":
    tmp_dir = Path(tempfile.mkdtemp(prefix="sec09_ch08_mock_"))
    orig_cwd = Path.cwd()
    try:
        os.chdir(tmp_dir)
        mem_root = tmp_dir / "memories"
        mem_root.mkdir(parents=True, exist_ok=True)
        db_path = tmp_dir / "sessions.db"

        registry = Registry()
        registry.register(
            Tool(
                name="dump_log",
                run=dump_log_handler,
                description="產生大量文字輸出以測試上下文縮減",
                input_schema={
                    "type": "object",
                    "properties": {"label": {"type": "string"}, "lines": {"type": "integer"}},
                },
                is_read_only=True,
                is_concurrency_safe=True,
            )
        )
        if hasattr(sec09_memory, "SessionSearch"):
            registry.register(sec09_memory.SessionSearch(db_path))

        session = SimSession(mode=BYPASS)
        hooks = Hooks()

        # Session 1：寫入記憶與會話日誌
        store_s1 = build_store(mem_root, db_path, session_id="sess-01")
        msgs_s1: list[dict] = [
            {"role": "user", "content": "記住：離線模擬測試一律不呼叫外部 API，並留意 Windows 路徑分隔字元。"}
        ]
        run_pipeline(
            msgs_s1,
            lambda _m: FakeResponse(
                stop_reason="end_turn",
                content=[Block(type="text", text="已記錄離線測試與跨平台路徑規範。")],
            ),
            registry,
            session,
            hooks,
            store=store_s1,
            summarizer=fake_summarizer,
        )

        # Session 2：先召回 <system-reminder>，再跑多輪 dump_log 搭配 context.manage()
        store_s2 = build_store(mem_root, db_path, session_id="sess-02")
        step = {"n": 0}

        def model_s2(_m: list[dict]) -> FakeResponse:
            step["n"] += 1
            if step["n"] <= 3:
                return FakeResponse(
                    stop_reason="tool_use",
                    content=[
                        Block(
                            type="tool_use",
                            id=f"call_{step['n']}",
                            name="dump_log",
                            input={"label": f"s2-turn-{step['n']}", "lines": 250},
                        )
                    ],
                )
            return FakeResponse(
                stop_reason="end_turn",
                content=[Block(type="text", text="已完成 Ch09 召回記憶與 Ch08 前置上下文管理串接驗證。")],
            )

        msgs_s2: list[dict] = [{"role": "user", "content": "請說明 mock test 的 Windows 路徑處理方式"}]
        reply_s2 = run_pipeline(
            msgs_s2,
            model_s2,
            registry,
            session,
            hooks,
            store=store_s2,
            summarizer=fake_summarizer,
        )

        print(f"Session 2 最終回覆：{reply_s2}")
        print(f"msgs_s2[0]（<system-reminder> 是否仍在）：\n{msgs_s2[0]['content']}")
        print(f"msgs_s2 總筆數：{len(msgs_s2)}")
        for idx, m in enumerate(msgs_s2):
            text_preview = str(m["content"])
            print(f"  [{idx}] role={m['role']} | len={len(text_preview)} | head={text_preview[:95]!r}")
    finally:
        os.chdir(orig_cwd)
        shutil.rmtree(tmp_dir, ignore_errors=True)
