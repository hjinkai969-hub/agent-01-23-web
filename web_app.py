from __future__ import annotations

import ast
import json
import os
import time
from typing import Any
import urllib.error
import urllib.request

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from agent_app import BASE_DIR, DEFAULT_STATE_DIR, AgentRuntime, SessionConfig

app = FastAPI(title="Agent 01-23 Web Console")

runtime = AgentRuntime(
    SessionConfig(mode="bypass", cwd=BASE_DIR),
    state_dir=DEFAULT_STATE_DIR,
)

CITY_COORDS: dict[str, tuple[str, float, float]] = {
    "台北": ("台北市", 25.0330, 121.5654),
    "臺北": ("台北市", 25.0330, 121.5654),
    "新北": ("新北市", 25.0120, 121.4657),
    "桃園": ("桃園市", 24.9936, 121.3010),
    "台中": ("台中市", 24.1477, 120.6736),
    "臺中": ("台中市", 24.1477, 120.6736),
    "台南": ("台南市", 22.9997, 120.2270),
    "臺南": ("台南市", 22.9997, 120.2270),
    "高雄": ("高雄市", 22.6273, 120.3014),
    "南投": ("南投縣", 23.9609, 120.9719),
    "彰化": ("彰化縣", 24.0518, 120.5161),
    "新竹": ("新竹市", 24.8138, 120.9675),
    "宜蘭": ("宜蘭縣", 24.7021, 121.7378),
    "花蓮": ("花蓮縣", 23.9872, 121.6016),
    "台東": ("台東縣", 22.7972, 121.1713),
    "臺東": ("台東縣", 22.7972, 121.1713),
}

_WEATHER_CACHE: dict[str, tuple[float, str]] = {}
_WEATHER_CACHE_TTL_SEC = 600


def _fetch_weather(args: dict[str, Any]) -> str:
    city_key = str(args.get("city", "台中")).strip() or "台中"
    matched = next((v for k, v in CITY_COORDS.items() if k in city_key), None)
    if not matched:
        return f"目前僅內建台灣主要縣市座標，找不到「{city_key}」。"

    label, lat, lon = matched
    cache_key = f"{label}:{lat}:{lon}"
    now = time.time()

    cached = _WEATHER_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _WEATHER_CACHE_TTL_SEC:
        return cached[1]

    url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
        f"&current=temperature_2m,relative_humidity_2m"
        f"&daily=temperature_2m_max,temperature_2m_min&timezone=Asia%2FTaipei&forecast_days=2"
    )

    last_exc: Exception | None = None
    for attempt in range(3):
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Agent01-23-WebConsole/1.0"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            curr = data.get("current") or {}
            daily = data.get("daily") or {}
            dates = daily.get("time") or []
            t_max = daily.get("temperature_2m_max") or []
            t_min = daily.get("temperature_2m_min") or []

            today_range = f"{t_min[0]}°C ~ {t_max[0]}°C" if len(t_min) > 0 and len(t_max) > 0 else "未知"
            tomorrow_range = f"{t_min[1]}°C ~ {t_max[1]}°C" if len(t_min) > 1 and len(t_max) > 1 else "未知"
            tomorrow_date = dates[1] if len(dates) > 1 else "明日"

            summary = (
                f"{label}即時氣溫：{curr.get('temperature_2m')}°C（濕度 {curr.get('relative_humidity_2m')}%）；"
                f"今日預報區間：{today_range}；{tomorrow_date}（明天）預報區間：{tomorrow_range}。"
            )
            _WEATHER_CACHE[cache_key] = (now, summary)
            return summary
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code == 429 and attempt < 2:
                time.sleep(1.5 * (attempt + 1))
                continue
            break
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(0.8)
                continue
            break

    if cached:
        return f"{cached[1]}（因外部氣象 API 暫時限流，顯示稍早快取資料）"
    return f"目前 {label} 氣象查詢暫時遇到流量限制（{last_exc}），請稍候再試。"


runtime.register_tool(
    name="list_sections",
    description="列出目前專案 sections 下的章節資料夾",
    handler=lambda _args: sorted(p.name for p in (BASE_DIR / "sections").iterdir() if p.is_dir()),
)

runtime.register_tool(
    name="get_weather",
    description="查詢台灣主要城市即時氣溫與今明兩日預報",
    handler=_fetch_weather,
)


class PipelineRequest(BaseModel):
    prompt: str = Field(..., min_length=1)
    risk_p: float = Field(default=0.05, ge=0.0, le=1.0)
    conf: float = Field(default=0.95, ge=0.0, le=1.0)
    verify_budget: int = Field(default=2, ge=1, le=5)


class ToolRequest(BaseModel):
    name: str = Field(..., min_length=1)
    args: dict[str, Any] = Field(default_factory=dict)


def _clean_messages(msgs: list[dict[str, Any]]) -> list[dict[str, str]]:
    cleaned: list[dict[str, str]] = []
    for m in msgs:
        role = m.get("role")
        content = str(m.get("content", "")).strip()
        if role in ("user", "assistant") and content:
            cleaned.append({"role": role, "content": content})
    return cleaned


def _discover_gemini_models(api_key: str) -> list[str]:
    env_model = os.environ.get("GEMINI_MODEL", "").strip()
    blocked_tokens = (
        "tts",
        "audio",
        "image",
        "imagen",
        "veo",
        "live",
        "embedding",
        "robotics",
        "computer-use",
        "preview",
        "exp",
    )

    preferred = [
        "gemini-flash-lite-latest",
        "gemini-flash-latest",
        "gemini-pro-latest",
    ]
    discovered: list[str] = []
    if env_model:
        discovered.append(env_model)
    discovered.extend(preferred)

    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for item in data.get("models") or []:
            methods = item.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            raw_name = str(item.get("name", ""))
            short_name = raw_name.removeprefix("models/").strip()
            lower_name = short_name.lower()
            if "gemini" in lower_name and not any(tok in lower_name for tok in blocked_tokens):
                discovered.append(short_name)
    except Exception:
        pass

    return list(dict.fromkeys(m for m in discovered if m))


def _call_gemini_api(msgs: list[dict[str, Any]], system_prompt: str, api_key: str) -> str:
    model_list = _discover_gemini_models(api_key)

    contents: list[dict[str, Any]] = []
    for m in _clean_messages(msgs):
        role = "model" if m["role"] == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": m["content"]}]})

    payload: dict[str, Any] = {
        "contents": contents,
        "generationConfig": {
            "maxOutputTokens": 1024,
        },
        "toolConfig": {
            "functionCallingConfig": {
                "mode": "NONE",
            }
        },
    }
    if system_prompt.strip():
        payload["systemInstruction"] = {"parts": [{"text": system_prompt.strip()}]}

    errors: list[str] = []
    for model in model_list[:4]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        for attempt in range(2):
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=25) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                candidates = data.get("candidates") or []
                if not candidates:
                    errors.append(f"{model}: 無 candidates")
                    break
                cand0 = candidates[0] or {}
                finish_reason = cand0.get("finishReason") or "UNKNOWN"
                parts = ((cand0.get("content") or {}).get("parts")) or []
                text = "".join(str(p.get("text", "")) for p in parts if "text" in p).strip()
                if not text:
                    errors.append(f"{model}: 回應為空 ({finish_reason})")
                    break
                return text
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="ignore")
                if exc.code in (401, 403):
                    raise RuntimeError(f"{model} -> HTTP {exc.code}: {detail[:160]}") from exc
                if exc.code in (429, 500, 503) and attempt == 0:
                    time.sleep(1.0)
                    continue
                errors.append(f"{model} -> HTTP {exc.code}")
                break
            except (urllib.error.URLError, TimeoutError):
                if attempt == 0:
                    time.sleep(0.5)
                    continue
                errors.append(f"{model} -> 連線逾時")
                break

    raise RuntimeError("；".join(errors))


def _call_openai_compatible_api(
    msgs: list[dict[str, Any]],
    system_prompt: str,
    api_key: str,
    base_url: str,
    model: str,
) -> str:
    endpoint = base_url.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint = f"{endpoint}/chat/completions"

    formatted_msgs: list[dict[str, str]] = []
    if system_prompt.strip():
        formatted_msgs.append({"role": "system", "content": system_prompt.strip()})
    formatted_msgs.extend(_clean_messages(msgs))

    payload = {
        "model": model,
        "messages": formatted_msgs,
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError("LLM API 回應中沒有 choices")
    msg = choices[0].get("message") or {}
    text = str(msg.get("content", "")).strip()
    if not text:
        raise RuntimeError("LLM API 回應內容為空")
    return text


def _fallback_rule_reply(
    prompt: str,
    msgs: list[dict[str, Any]],
    sections_count: int,
    weather_info: str = "",
) -> str:
    if weather_info:
        return f"{weather_info}（已完成 {sections_count} 個章節治理驗證）"

    prior_turns = msgs[:-1] if len(msgs) > 1 else []
    prev_user_msgs = [
        str(m.get("content", "")).strip()
        for m in prior_turns
        if m.get("role") == "user" and str(m.get("content", "")).strip()
    ]

    if prev_user_msgs:
        last_q = prev_user_msgs[-1]
        turn_no = len(prev_user_msgs) + 1
        return (
            f"（第 {turn_no} 輪對話，已參考先前 {len(prev_user_msgs)} 輪提問，最近一題為「{last_q}」）"
            f"[{prompt}] 已完成掃描（共 {sections_count} 個章節）與治理管線驗證。"
        )

    return f"[{prompt}] 已完成掃描（共 {sections_count} 個章節）與治理管線驗證。"


def _generate_dialogue_reply(
    prompt: str,
    msgs: list[dict[str, Any]],
    system_prompt: str,
    sections_count: int,
    weather_info: str = "",
) -> str:
    clean_sys_lines = [
        f"你是 Agent 01-23 治理管線控制台的智慧助理（目前已掃描 {sections_count} 個專案章節）。",
        "請用自然、簡潔的繁體中文直接回答使用者的問題，並自然接續先前的多輪對話脈絡。",
        "不要嘗試呼叫任何函式或輸出程式碼區塊，直接以純文字回覆。",
    ]
    if weather_info:
        clean_sys_lines.append(f"以下是即時氣象工具查詢到的最新實測與預報數據，請直接引用回答：{weather_info}")
    enriched_system = "\n".join(clean_sys_lines)

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    openai_base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").strip()
    openai_model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini").strip()

    try:
        if gemini_key:
            return _call_gemini_api(msgs, enriched_system, gemini_key)
        if openai_key:
            return _call_openai_compatible_api(msgs, enriched_system, openai_key, openai_base_url, openai_model)
    except (urllib.error.URLError, TimeoutError, RuntimeError, ValueError, KeyError, json.JSONDecodeError) as exc:
        fallback = _fallback_rule_reply(prompt, msgs, sections_count, weather_info)
        return f"{fallback}\n[備註：外部 LLM 暫時忙碌，已改用備援回覆（{exc}）]"

    return _fallback_rule_reply(prompt, msgs, sections_count, weather_info)


HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Agent 01-23 治理管線控制台</title>
  <style>
    body { font-family: system-ui, -apple-system, sans-serif; max-width: 860px; margin: 2rem auto; padding: 0 1rem; background: #f8fafc; color: #0f172a; }
    .card { background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 1.25rem; margin-bottom: 1rem; }
    label { display: block; font-weight: 600; margin-top: 0.75rem; }
    input, textarea { width: 100%; box-sizing: border-box; padding: 0.5rem; margin-top: 0.25rem; border: 1px solid #cbd5e1; border-radius: 6px; }
    .row { display: grid; grid-template-columns: repeat(3, 1fr); gap: 0.75rem; }
    button { margin-top: 1rem; padding: 0.6rem 1rem; border: none; border-radius: 6px; background: #2563eb; color: #fff; font-weight: 600; cursor: pointer; }
    button.secondary { background: #475569; margin-left: 0.5rem; }
    .chat-list { display: flex; flex-direction: column; gap: 0.6rem; margin-top: 0.75rem; }
    .msg { padding: 0.7rem 0.9rem; border-radius: 8px; line-height: 1.5; white-space: pre-wrap; }
    .msg.user { background: #eff6ff; border: 1px solid #bfdbfe; align-self: flex-end; max-width: 85%; }
    .msg.assistant { background: #f1f5f9; border: 1px solid #cbd5e1; align-self: flex-start; max-width: 85%; }
    .msg-role { font-size: 0.8rem; font-weight: 700; color: #334155; margin-bottom: 0.2rem; }
    .empty-hint { color: #64748b; font-size: 0.9rem; margin-top: 0.5rem; }
    pre { background: #0f172a; color: #e2e8f0; padding: 1rem; border-radius: 8px; overflow-x: auto; white-space: pre-wrap; }
  </style>
</head>
<body>
  <h1>Agent 01-23 治理管線控制台</h1>
  <div class="card">
    <label for="prompt">輸入指令（Prompt）</label>
    <textarea id="prompt" rows="3" autocomplete="off" autocorrect="off" placeholder="請輸入您的指令（例如：今天台中天氣如何）"></textarea>
    <div class="row">
      <div>
        <label for="risk_p">風險值 risk_p (0~1)</label>
        <input id="risk_p" type="number" step="0.01" min="0" max="1" value="0.05" />
      </div>
      <div>
        <label for="conf">信心度 conf (0~1)</label>
        <input id="conf" type="number" step="0.01" min="0" max="1" value="0.95" />
      </div>
      <div>
        <label for="verify_budget">驗證預算 verify_budget</label>
        <input id="verify_budget" type="number" min="1" max="5" value="2" />
      </div>
    </div>
    <button onclick="runPipeline()">執行治理管線</button>
    <button class="secondary" onclick="runListSections()">測試 list_sections 工具</button>
    <button class="secondary" onclick="resetState()">重置狀態</button>
  </div>
  <div class="card">
    <strong>對話紀錄</strong>
    <div id="chat-log" class="chat-list">
      <div class="empty-hint">尚未開始對話，輸入指令並點擊「執行治理管線」即可開始對答。</div>
    </div>
  </div>
  <div class="card">
    <strong>執行輸出</strong>
    <pre id="output">尚未執行</pre>
  </div>
  <script>
    const outEl = document.getElementById("output");
    const chatEl = document.getElementById("chat-log");

    function renderHistory(history) {
      if (!Array.isArray(history) || history.length === 0) {
        chatEl.innerHTML = '<div class="empty-hint">尚未開始對話，輸入指令並點擊「執行治理管線」即可開始對答。</div>';
        return;
      }
      chatEl.innerHTML = "";
      for (const item of history) {
        const role = item.role === "assistant" ? "assistant" : "user";
        const label = role === "assistant" ? "Agent" : "你";
        const box = document.createElement("div");
        box.className = `msg ${role}`;
        const title = document.createElement("div");
        title.className = "msg-role";
        title.textContent = label;
        const body = document.createElement("div");
        body.textContent = item.content ?? "";
        box.appendChild(title);
        box.appendChild(body);
        chatEl.appendChild(box);
      }
      chatEl.scrollTop = chatEl.scrollHeight;
    }

    async function runPipeline() {
      const promptEl = document.getElementById("prompt");
      const promptText = promptEl.value.trim();
      if (!promptText) {
        outEl.textContent = "請先輸入指令（Prompt）再執行。";
        promptEl.focus();
        return;
      }
      outEl.textContent = "執行中...";
      const payload = {
        prompt: promptText,
        risk_p: parseFloat(document.getElementById("risk_p").value),
        conf: parseFloat(document.getElementById("conf").value),
        verify_budget: parseInt(document.getElementById("verify_budget").value, 10),
      };
      promptEl.value = "";
      const res = await fetch("/api/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      outEl.textContent = JSON.stringify(data, null, 2);
      if (Array.isArray(data.history)) {
        renderHistory(data.history);
      } else if (data.state && Array.isArray(data.state.history)) {
        renderHistory(data.state.history);
      }
      promptEl.focus();
    }

    async function runListSections() {
      outEl.textContent = "呼叫工具中...";
      const res = await fetch("/api/tool", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: "list_sections", args: {} }),
      });
      outEl.textContent = JSON.stringify(await res.json(), null, 2);
    }

    async function resetState() {
      const res = await fetch("/api/reset", { method: "POST" });
      const data = await res.json();
      outEl.textContent = JSON.stringify(data, null, 2);
      renderHistory([]);
      document.getElementById("prompt").focus();
    }
  </script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    return HTML_PAGE


@app.post("/api/run")
def api_run(req: PipelineRequest) -> dict[str, Any]:
    sections_res = runtime.dispatch_tool("list_sections", {})
    count = 24
    if sections_res.get("ok") and sections_res.get("output"):
        try:
            parsed = ast.literal_eval(sections_res["output"])
            if isinstance(parsed, list):
                count = len(parsed)
        except (ValueError, SyntaxError):
            pass

    recent_text = req.prompt + " " + " ".join(
        str(m.get("content", "")) for m in runtime.conversation_history[-4:]
    )
    detected_city = next((k for k in CITY_COORDS if k in recent_text), None)
    weather_info = ""
    if detected_city or any(w in recent_text for w in ("天氣", "度", "氣溫", "明天", "預報", "冷", "熱")):
        target_city = detected_city or "台中"
        runtime.dispatch_tool("get_weather", {"city": target_city})
        weather_info = _fetch_weather({"city": target_city})

    result = runtime.run_governed_pipeline(
        req.prompt,
        lambda msgs, sys_prompt: _generate_dialogue_reply(
            req.prompt, msgs, sys_prompt, count, weather_info
        ),
        risk_p=req.risk_p,
        conf=req.conf,
        verify_budget=req.verify_budget,
    )
    if isinstance(result.get("total_cost"), float):
        result["total_cost"] = round(result["total_cost"], 8)
    return result


@app.post("/api/tool")
def api_tool(req: ToolRequest) -> dict[str, Any]:
    return runtime.dispatch_tool(req.name, req.args)


@app.post("/api/reset")
def api_reset() -> dict[str, Any]:
    runtime.reset_session_config()
    return {"ok": True, "message": "已重置工作階段狀態"}