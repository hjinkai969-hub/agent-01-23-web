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
for p in (
    str(SECTION_02_SRC),
    str(SECTION_03_SRC),
    str(SECTION_04_SRC),
    str(SECTION_08_SRC),
):
    if p not in sys.path:
        sys.path.insert(0, p)

import context as sec08_context  # noqa: E402
from hooks import Hooks  # noqa: E402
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
    lines = (tool_input or {}).get("lines", 3000)
    return "\n".join(
        f"{label}-line-{i:04d}: payload-data-for-context-compaction-check"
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


def run_turn(
    messages: list[dict],
    model,
    registry: Registry,
    session: SimSession,
    hooks: Hooks,
    summarizer=None,
    max_steps: int = 12,
) -> str:
    for _ in range(max_steps):
        if hasattr(sec08_context, "manage"):
            messages = sec08_context.manage(messages, summarizer=summarizer)
        response = model(messages)
        messages.append({"role": "assistant", "content": response.content})
        if response.stop_reason != "tool_use":
            return final_text(response)
        results = [
            dispatch_block(block, registry, session, hooks)
            for block in response.content
            if block.type == "tool_use"
        ]
        messages.append({"role": "user", "content": results})
    raise RuntimeError("hit max_steps without end_turn")


def make_model():
    step = {"n": 0}

    def model(_messages: list[dict]) -> FakeResponse:
        step["n"] += 1
        if step["n"] <= 8:
            return FakeResponse(
                stop_reason="tool_use",
                content=[
                    Block(
                        type="tool_use",
                        id=f"call_{step['n']}",
                        name="dump_log",
                        input={"label": f"turn-{step['n']}", "lines": 3000},
                    )
                ],
            )
        return FakeResponse(
            stop_reason="end_turn",
            content=[
                Block(
                    type="text",
                    text="已完成 8 輪大型工具輸出與前置上下文管理驗證。",
                )
            ],
        )

    return model


def fake_summarizer(chunk_messages: list[dict]) -> str:
    return (
        f"[摘要] 已壓縮 {len(chunk_messages)} 則中間歷史訊息，"
        "保留首尾與最新工具結果。"
    )


if __name__ == "__main__":
    tmp_dir = Path(tempfile.mkdtemp(prefix="sec08_mock_"))
    orig_cwd = Path.cwd()
    try:
        # 將持久化輸出寫入暫存目錄，避免污染專案根目錄
        os.chdir(tmp_dir)

        registry = Registry()
        registry.register(
            Tool(
                name="dump_log",
                run=dump_log_handler,
                description="產生大量文字輸出以測試上下文縮減",
                input_schema={
                    "type": "object",
                    "properties": {
                        "label": {"type": "string"},
                        "lines": {"type": "integer"},
                    },
                },
                is_read_only=True,
                is_concurrency_safe=True,
            )
        )

        session = SimSession(mode=BYPASS)
        hooks = Hooks()

        # 1. 無 summarizer：僅跑 _budget 與 _micro
        messages_no_sum: list[dict] = [
            {"role": "user", "content": "請連續 dump_log 八次測試情境管理"}
        ]
        reply_no_sum = run_turn(
            messages_no_sum,
            make_model(),
            registry,
            session,
            hooks,
            summarizer=None,
        )
        print(f"無 summarizer 最終回覆：{reply_no_sum}")
        print(f"無 summarizer 時 messages[] 筆數：{len(messages_no_sum)}")
        for idx, m in enumerate(messages_no_sum):
            preview = str(m["content"])
            print(
                f"  [無摘要 {idx}] role={m['role']} | len={len(preview)} "
                f"| head={preview[:90]!r}"
            )

        # 2. 有 summarizer：超過門檻時觸發 _auto 壓縮中間歷史
        messages_with_sum: list[dict] = [
            {"role": "user", "content": "請連續 dump_log 八次並測試摘要壓縮"}
        ]
        reply_with_sum = run_turn(
            messages_with_sum,
            make_model(),
            registry,
            session,
            hooks,
            summarizer=fake_summarizer,
        )
        print(f"\n有 summarizer 最終回覆：{reply_with_sum}")
        print(f"有 summarizer 時 messages[] 筆數：{len(messages_with_sum)}")
        for idx, m in enumerate(messages_with_sum):
            preview = str(m["content"])
            print(
                f"  [有摘要 {idx}] role={m['role']} | len={len(preview)} "
                f"| head={preview[:110]!r}"
            )
    finally:
        os.chdir(orig_cwd)
        shutil.rmtree(tmp_dir, ignore_errors=True)
