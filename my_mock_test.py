import sys
from dataclasses import dataclass

sys.stdout.reconfigure(encoding="utf-8")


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


def run_tool(name: str, tool_input: dict | None) -> str:
    tool_input = tool_input or {}
    if name == "get_weather":
        city = tool_input.get("city", "未知地點")
        return f"{city} 目前晴朗、氣溫 24°C"
    return f"未知工具：{name}"


def run_turn(messages: list[dict], model, max_steps: int = 10) -> str:
    for step in range(max_steps):
        response = model(messages)
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason != "tool_use":
            return final_text(response)

        results = []
        for block in response.content:
            if block.type == "tool_use":
                tool_output = run_tool(block.name, block.input)
                results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": tool_output,
                })
        messages.append({"role": "user", "content": results})

    raise RuntimeError("hit max_steps without end_turn")


def make_mock_model():
    """第一輪先叫工具查台北天氣，拿到工具結果後再回覆；第二輪直接延續前文回答。"""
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
                        text="根據查詢結果，台北目前 24°C 晴朗，出門不用特別帶傘。",
                    )
                ],
            )
        return FakeResponse(
            stop_reason="end_turn",
            content=[
                Block(
                    type="text",
                    text=f"延續前面台北的紀錄，目前共有 {len(messages)} 筆訊息狀態可供判斷。",
                )
            ],
        )

    return fake_model


if __name__ == "__main__":
    messages: list[dict] = []
    mock_model = make_mock_model()
    turns = [
        "台北現在天氣如何？要不要帶傘？",
        "那明天呢？",
    ]

    for turn_idx, user_text in enumerate(turns, start=1):
        print(f"\n=== 第 {turn_idx} 輪使用者輸入：{user_text} ===")
        messages.append({"role": "user", "content": user_text})
        reply = run_turn(messages, mock_model)
        print(f"助理回覆：{reply}")
        print(f"目前 messages[] 長度：{len(messages)}")
        for i, m in enumerate(messages):
            print(f"  [{i}] role={m['role']} | content={m['content']}")