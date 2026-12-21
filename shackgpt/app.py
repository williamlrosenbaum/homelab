"""ShackGPT backend: sits between the public website and Ollama.

It checks the limits, adds the system prompt, and streams Ollama's reply back
to the browser as newline-delimited JSON events:
  {"type": "queued", "position": 2}
  {"type": "token", "text": "Hello"}
  {"type": "done", "model": "qwen3:4b", "tokens": 120, "seconds": 3.6, "tps": 33.3}
  {"type": "error", "message": "..."}
"""
import asyncio
import hashlib
import json
import logging
import os
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

# ---- Settings: override any of these in docker-compose.yml under environment ----
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://ollama:11434")
MODEL = os.getenv("MODEL", "qwen3:4b")
ENABLED = os.getenv("SHACKGPT_ENABLED", "true").lower() == "true"
# true for models that write hidden reasoning ending in </think> (qwen3:4b);
# false for models that answer directly (qwen3:4b-instruct-2507), so replies stream right away
HIDE_THINKING = os.getenv("HIDE_THINKING", "true").lower() == "true"

def setting(name: str, default: int) -> int:
    return int(os.getenv(name, default))

MAX_WAITING = setting("MAX_WAITING", 3)          # requests allowed to wait while one is generating
RATE_LIMIT = setting("RATE_LIMIT", 20)           # messages per visitor...
RATE_WINDOW = setting("RATE_WINDOW", 3600)       # ...per this many seconds
MAX_CHARS = setting("MAX_CHARS", 1000)           # longest message a visitor can send
MAX_HISTORY = setting("MAX_HISTORY", 10)         # most recent messages sent to the model
NUM_PREDICT = setting("NUM_PREDICT", 1024)       # longest reply incl. reasoning, in tokens
NUM_CTX = setting("NUM_CTX", 4096)               # context window, in tokens
REQUEST_TIMEOUT = setting("REQUEST_TIMEOUT", 90) # seconds before a reply is cut off

PROMPT_FILE = Path(os.getenv("PROMPT_FILE", Path(__file__).parent / "system-prompt.txt"))


def system_prompt() -> str:
    """Read the prompt on every request, so edits apply without a restart."""
    return PROMPT_FILE.read_text(encoding="utf-8")


logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger("shackgpt")

app = FastAPI(title="ShackGPT", docs_url=None, redoc_url=None, openapi_url=None)

gpu = asyncio.Semaphore(1)                 # one reply at a time on the 4 GB GPU
in_line = 0                                # generating + waiting
hits: dict[str, deque] = defaultdict(deque)


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    messages: list[Message]


class ThinkFilter:
    """Hides the model's reasoning so visitors only see the answer.

    qwen3:4b on this Ollama ignores "think": False and writes its reasoning
    straight into the reply, often WITHOUT the opening <think> tag, ending it
    with </think>. So everything is held back until </think> shows up, then
    only the text after it is passed on. If a reply never contains </think>,
    the held text is released at the end, so nothing is lost.
    """
    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self, enabled: bool = True):
        self.buf = ""
        self.answering = not enabled   # True once we're past the reasoning

    def feed(self, text: str) -> str:
        if self.answering:
            return text
        self.buf += text
        i = self.buf.find(self.CLOSE)
        if i < 0:
            return ""
        rest = self.buf[i + len(self.CLOSE):]
        self.buf = ""
        self.answering = True
        return rest

    def flush(self) -> str:
        rest = "" if self.answering else self.buf.replace(self.OPEN, "")
        self.buf = ""
        return rest

    @property
    def thinking(self) -> bool:
        return not self.answering and bool(self.buf.strip())


def visitor_id(request: Request) -> str:
    """Hashed visitor IP. Cloudflare puts the real IP in CF-Connecting-IP."""
    ip = (
        request.headers.get("cf-connecting-ip")
        or request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        or (request.client.host if request.client else "unknown")
    )
    return hashlib.sha256(ip.encode()).hexdigest()[:12]


def over_rate_limit(visitor: str) -> bool:
    now = time.time()
    q = hits[visitor]
    while q and now - q[0] > RATE_WINDOW:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        return True
    q.append(now)
    return False


def refuse(status: int, message: str) -> JSONResponse:
    return JSONResponse({"message": message}, status_code=status)


def event(**data) -> bytes:
    return (json.dumps(data) + "\n").encode()


@app.get("/api/health")
async def health():
    return {"ok": True}


@app.get("/api/status")
async def status():
    if not ENABLED:
        state = "napping"
    elif in_line > 0:
        state = "busy"
    else:
        state = "online"
    return {"status": state, "in_line": in_line, "model": MODEL}


@app.post("/api/chat")
async def chat(body: ChatRequest, request: Request):
    global in_line

    if not ENABLED:
        return refuse(503, "ShackGPT is napping right now. Check back later.")
    if not body.messages or body.messages[-1].role != "user":
        return refuse(400, "Send a message first.")
    if any(m.role == "user" and len(m.content) > MAX_CHARS for m in body.messages):
        return refuse(400, f"Messages can be up to {MAX_CHARS} characters.")
    if not body.messages[-1].content.strip():
        return refuse(400, "Send a message first.")
    if in_line >= 1 + MAX_WAITING:
        return refuse(503, "ShackGPT is busy with other visitors. Try again in a minute.")

    visitor = visitor_id(request)
    if over_rate_limit(visitor):
        return refuse(429, f"You've hit the limit of {RATE_LIMIT} messages an hour. The shack needs a breather.")

    history = [m.model_dump() for m in body.messages[-MAX_HISTORY:]]
    payload = {
        "model": MODEL,
        "messages": [{"role": "system", "content": system_prompt()}] + history,
        "stream": True,
        "think": False,
        "keep_alive": "30m",
        "options": {"num_predict": NUM_PREDICT, "num_ctx": NUM_CTX},
    }

    async def stream():
        global in_line
        in_line += 1
        started = time.time()
        tokens = 0
        outcome = "ok"
        try:
            if gpu.locked():
                yield event(type="queued", position=in_line - 1)
            async with gpu:
                timeout = httpx.Timeout(10.0, read=REQUEST_TIMEOUT)
                async with httpx.AsyncClient(timeout=timeout) as client:
                    async with client.stream("POST", f"{OLLAMA_URL}/api/chat", json=payload) as res:
                        if res.status_code != 200:
                            outcome = f"ollama_{res.status_code}"
                            yield event(type="error", message="The model had a problem. Try again.")
                            return
                        think = ThinkFilter(HIDE_THINKING)
                        started_text = False
                        told_thinking = False
                        async for line in res.aiter_lines():
                            if not line:
                                continue
                            chunk = json.loads(line)
                            text = think.feed(chunk.get("message", {}).get("content", ""))
                            if chunk.get("done"):
                                text += think.flush()
                            if think.thinking and not told_thinking:
                                told_thinking = True
                                yield event(type="thinking")
                            if not started_text:
                                text = text.lstrip()       # drop blank lines left by a think block
                            if text:
                                started_text = True
                                yield event(type="token", text=text)
                            if chunk.get("done"):
                                tokens = chunk.get("eval_count", 0)
                                gen_s = chunk.get("eval_duration", 0) / 1e9
                                tps = round(tokens / gen_s, 1) if gen_s else 0
                                yield event(type="done", model=MODEL, tokens=tokens,
                                            seconds=round(time.time() - started, 1), tps=tps)
                            if time.time() - started > REQUEST_TIMEOUT:
                                outcome = "timeout"
                                yield event(type="error", message="That reply took too long, so I cut it off.")
                                return
        except httpx.HTTPError:
            outcome = "ollama_unreachable"
            yield event(type="error", message="ShackGPT can't reach the model right now. Try again soon.")
        except asyncio.CancelledError:
            outcome = "stopped"            # visitor pressed Stop or closed the tab
            raise
        finally:
            in_line -= 1
            log.info(json.dumps({"t": int(started), "visitor": visitor, "outcome": outcome,
                                 "tokens": tokens, "seconds": round(time.time() - started, 1)}))

    return StreamingResponse(stream(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
