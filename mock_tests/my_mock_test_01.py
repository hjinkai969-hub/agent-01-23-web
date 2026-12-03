from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent.parent
SEC01_SRC = BASE_DIR / "sections" / "01-agent-loop" / "src"
_sec01_matches = sorted((BASE_DIR / "sections").glob("01-*/src"))
if _sec01_matches:
    SEC01_SRC = _sec01_matches[0]

for p in (BASE_DIR, SEC01_SRC):
    if p.exists() and str(p) not in sys.path:
        sys.path.insert(0, str(p))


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
    if name == "lookup_city":
        city = (tool_input or {}).get("city", "未知地點")
        return f"{city}：晴時多雲，氣溫 23°C"
    return f"Unknown tool: {name}"


def run_turn(messages: list[dict], model, max_steps: int = 10) -> str:
    for _ in range(max_steps):
        response = model(messages)
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason != "tool_use":
            return final_text(response)

        results = []
        for block in response.content:
            if block.type == "tool_use":
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": run_tool(block.name, block.input),
                    }
                )
        messages.append({"role": "user", "content": results})

    raise RuntimeError("hit max_steps without end_turn")


def make_mock_model():
    step = {"n": 0}

    def fake_model(messages: list[dict]) -> FakeResponse:
        step["n"] += 1
        n = step["n"]
        if n == 1:
            return FakeResponse(
                stop_reason="tool_use",
                content=[Block(type="tool_use", id="c_1", name="lookup_city", input={"city": "台北"})],
            )
        if n == 2:
            return FakeResponse(
                stop_reason="end_turn",
                content=[Block(type="text", text="台北目前 23°C，晴時多雲。")],
            )
        return FakeResponse(
            stop_reason="end_turn",
            content=[Block(type="text", text=f"第 2 輪沿用先前對話（共 {len(messages)} 則訊息）並回覆。")],
        )

    return fake_model


def main() -> None:
    print("第 1 章根目錄（POSIX）：", BASE_DIR.as_posix())
    messages: list[dict] = []
    model = make_mock_model()
    turns = ["台北天氣如何？", "那明天呢？"]

    for idx, user_text in enumerate(turns, start=1):
        messages.append({"role": "user", "content": user_text})
        reply = run_turn(messages, model, max_steps=5)
        print(f"第 {idx} 輪回覆：{reply} | messages[] 長度={len(messages)}")


if __name__ == "__main__":
    main()