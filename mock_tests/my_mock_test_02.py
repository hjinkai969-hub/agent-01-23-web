from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE_DIR = Path(__file__).resolve().parent.parent
_sec02_matches = sorted((BASE_DIR / "sections").glob("02-*/src"))
SEC02_SRC = _sec02_matches[0] if _sec02_matches else BASE_DIR / "sections" / "02-tool-use" / "src"

for p in (BASE_DIR, SEC02_SRC):
    if p.exists() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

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


def dispatch_block(block: Block, registry: Registry) -> dict:
    """依工具名稱查表執行；找不到工具時回傳錯誤 tool_result 而不中斷迴圈。"""
    tool = registry.get(block.name)
    if tool is None:
        return {
            "type": "tool_result",
            "tool_use_id": block.id,
            "is_error": True,
            "content": f"Error: unknown tool '{block.name}'",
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


def run_turn(messages: list[dict], model, registry: Registry, max_steps: int = 10) -> str:
    for _ in range(max_steps):
        response = model(messages)
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason != "tool_use":
            return final_text(response)

        results = [
            dispatch_block(block, registry)
            for block in response.content
            if block.type == "tool_use"
        ]
        messages.append({"role": "user", "content": results})

    raise RuntimeError("hit max_steps without end_turn")


def make_mock_model():
    """第 1 輪呼叫已註冊的 get_weather；第 2 輪故意呼叫不存在的 missing_tool 測試容錯。"""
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
                    Block(
                        type="text",
                        text="台北目前 24°C 晴朗，出門不用特別帶傘。",
                    )
                ],
            )
        if idx == 3:
            return FakeResponse(
                stop_reason="tool_use",
                content=[
                    Block(
                        type="tool_use",
                        id="tool_002",
                        name="missing_tool",
                        input={"query": "test"},
                    )
                ],
            )
        return FakeResponse(
            stop_reason="end_turn",
            content=[
                Block(
                    type="text",
                    text=f"即使剛才呼叫了未知工具，迴圈仍正常繼續（目前 messages[] 共 {len(messages)} 筆）。",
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
            description="查詢指定城市的目前天氣",
            input_schema={
                "type": "object",
                "properties": {"city": {"type": "string"}},
                "required": ["city"],
            },
            is_read_only=True,
            is_concurrency_safe=True,
        )
    )

    messages: list[dict] = []
    mock_model = make_mock_model()
    turns = [
        "台北現在天氣如何？要不要帶傘？",
        "幫我用 missing_tool 查一下資料",
    ]

    for turn_idx, user_text in enumerate(turns, start=1):
        print(f"\n=== 第 {turn_idx} 輪使用者輸入：{user_text} ===")
        messages.append({"role": "user", "content": user_text})
        reply = run_turn(messages, mock_model, registry)
        print(f"助理回覆：{reply}")
        print(f"目前 messages[] 長度：{len(messages)}")
        for i, m in enumerate(messages):
            print(f"  [{i}] role={m['role']} | content={m['content']}")