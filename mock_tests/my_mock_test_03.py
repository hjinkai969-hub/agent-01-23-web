from dataclasses import dataclass
from pathlib import Path
import sys

sys.stdout.reconfigure(encoding="utf-8")

BASE_DIR = Path(__file__).resolve().parent.parent
SECTION_02_SRC = BASE_DIR / "sections" / "02-tool-runtime" / "src"
SECTION_03_SRC = BASE_DIR / "sections" / "03-permission-sandbox" / "src"
for p in (str(SECTION_02_SRC), str(SECTION_03_SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)

from permissions import ACCEPT_EDITS, BYPASS, PLAN, decide  # noqa: E402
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


def final_text(response: FakeResponse) -> str:
    return "".join(b.text for b in response.content if b.type == "text")


def get_weather_handler(tool_input: dict) -> str:
    city = (tool_input or {}).get("city", "未知地點")
    return f"{city} 目前晴朗、氣溫 24°C"


def write_note_handler(tool_input: dict) -> str:
    path = (tool_input or {}).get("path", "note.txt")
    return f"已寫入檔案：{path}"


def dispatch_block(
    block: Block,
    registry: Registry,
    mode: str,
    allow_rules: set[str],
    approver,
) -> dict:
    tool = registry.get(block.name)
    if tool is None:
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "is_error": True,
            "content": f"Error: unknown tool '{block.name}'",
        }

    decision = decide(tool, mode, allow_rules)
    if decision == "deny":
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "is_error": True,
            "content": f"{block.name} not allowed in {mode} mode",
        }
    if decision == "ask" and not approver(block.name, block.input or {}):
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "is_error": True,
            "content": f"{block.name} denied by user",
        }

    try:
        output = tool.run(block.input or {})
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "content": str(output),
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
    mode: str = "default",
    allow_rules: set[str] | None = None,
    approver=None,
    max_steps: int = 10,
) -> str:
    allow_rules = allow_rules or set()
    approver = approver or (lambda _name, _inp: False)

    for _ in range(max_steps):
        response = model(messages)
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason != "tool_use":
            return final_text(response)

        results = [
            dispatch_block(block, registry, mode, allow_rules, approver)
            for block in response.content
            if block.type == "tool_use"
        ]
        messages.append({"role": "user", "content": results})

    raise RuntimeError("hit max_steps without end_turn")


def make_mock_model():
    call_count = {"n": 0}

    def fake_model(messages: list[dict]) -> FakeResponse:
        call_count["n"] += 1
        idx = call_count["n"]

        if idx == 1:
            return FakeResponse(
                stop_reason="tool_use",
                content=[
                    Block(
                        type="tool_use",
                        id="tool_001",
                        name="get_weather",
                        input={"city": "台北"},
                    )
                ],
            )
        if idx == 2:
            return FakeResponse(
                stop_reason="end_turn",
                content=[
                    Block(type="text", text="PLAN 模式下唯讀查詢放行：台北目前 24°C 晴朗。")
                ],
            )
        if idx == 3:
            return FakeResponse(
                stop_reason="tool_use",
                content=[
                    Block(
                        type="tool_use",
                        id="tool_002",
                        name="write_note",
                        input={"path": "plan.md"},
                    )
                ],
            )
        return FakeResponse(
            stop_reason="end_turn",
            content=[
                Block(
                    type="text",
                    text=f"寫入請求已被權限層攔截，迴圈仍正常繼續（目前 messages[] 共 {len(messages)} 筆）。",
                )
            ],
        )

    return fake_model


if __name__ == "__main__":
    registry = Registry()
    registry.register(
        Tool(
            name="get_weather",
            run=get_weather_handler,
            description="查詢指定城市天氣（唯讀）",
            input_schema={"type": "object", "properties": {"city": {"type": "string"}}},
            is_read_only=True,
            is_concurrency_safe=True,
        )
    )
    registry.register(
        Tool(
            name="write_note",
            run=write_note_handler,
            description="寫入筆記檔案（有副作用）",
            input_schema={"type": "object", "properties": {"path": {"type": "string"}}},
            is_read_only=False,
            is_edit=True,
        )
    )

    messages: list[dict] = []
    mock_model = make_mock_model()
    turns = [
        "先查一下台北天氣",
        "順便把結果寫進 plan.md",
    ]

    for turn_idx, user_text in enumerate(turns, start=1):
        print(f"\n=== 第 {turn_idx} 輪（mode={PLAN}）使用者輸入：{user_text} ===")
        messages.append({"role": "user", "content": user_text})
        reply = run_turn(messages, mock_model, registry, mode=PLAN)
        print(f"助理回覆：{reply}")
        print(f"目前 messages[] 長度：{len(messages)}")
        for i, m in enumerate(messages):
            print(f"  [{i}] role={m['role']} | content={m['content']}")
