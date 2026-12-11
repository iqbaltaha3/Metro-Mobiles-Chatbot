"""FastAPI transport around the existing agent, tools and JSON session memory."""

import asyncio
import logging
import queue
import re
import threading
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

import config
import llm
from agent_io import use_interaction
from agent_state import load_state


app = FastAPI(title="Metro Mobiles API")
FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
COOKIE = "metro_session"
SESSION_PATTERN = re.compile(r"^[a-f0-9]{32}$")
GREETING = "Hi! I'm Metro Mobiles' AI assistant, here to help you find great phones at discounted prices."
logger = logging.getLogger(__name__)


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: str = "chat"
    message: str = Field(min_length=1, max_length=config.WEB_MAX_MESSAGE_CHARS)


class FormResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: str = "visit_form_response"
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    consent: bool
    name: str = Field(default="", max_length=150)
    address: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def require_details(self):
        if self.consent and (not self.name.strip() or not self.address.strip()):
            raise ValueError("Name and address are required.")
        return self


class BrowserSession:
    def __init__(self, session_id):
        self.session_id = session_id
        self.sockets = set()
        self.busy = False
        self.pending = None
        self.form_answers = queue.Queue(maxsize=1)
        self.lock = threading.Lock()
        self.task = None

    async def broadcast(self, event):
        for socket in tuple(self.sockets):
            try:
                await socket.send_json(event)
            except (RuntimeError, WebSocketDisconnect, OSError):
                self.sockets.discard(socket)


sessions = {}


def browser_session(session_id):
    if not session_id or not SESSION_PATTERN.fullmatch(session_id):
        raise HTTPException(401, "Open the chat page first.")
    if session_id not in sessions:
        sessions[session_id] = BrowserSession(session_id)
    return sessions[session_id]


class WebInteraction:
    """Bridge a synchronous tool worker to this browser session's event loop."""

    def __init__(self, session, loop):
        self.session = session
        self.loop = loop
        self.last_form_id = None

    def emit(self, event):
        asyncio.run_coroutine_threadsafe(self.session.broadcast(event), self.loop).result(timeout=15)

    def tool_started(self, name):
        labels = {
            "get_catalog_context": "Checking the catalog…",
            "compare_online_prices": "Checking Amazon and Flipkart…",
            "collect_visit_form": "Planning your store visit…",
            "simulate_payment": "Running the payment demo…",
        }
        self.emit({"type": "progress", "message": labels.get(name, "One moment…")})

    def collect_visit(self, company, model, language, suggested_at):
        request = {"type": "visit_form", "request_id": uuid4().hex, "company": company,
                   "model": model, "language": language, "suggested_visit_at": suggested_at,
                   "delay_minutes": config.STORE_VISIT_DELAY_MINUTES}
        with self.session.lock:
            self.session.form_answers = queue.Queue(maxsize=1)
            self.session.pending = request
        self.last_form_id = request["request_id"]
        self.emit(request)
        timed_out = False
        try:
            return self.session.form_answers.get(timeout=config.WEB_FORM_TIMEOUT)
        except queue.Empty:
            timed_out = True
            return {"consent": False}
        finally:
            with self.session.lock:
                self.session.pending = None
            self.emit({"type": "form_closed", "request_id": request["request_id"], "expired": timed_out})

    def tool_completed(self, name, result):
        if name == "collect_visit_form" and result.get("form_saved"):
            self.emit({"type": "visit_scheduled", "request_id": self.last_form_id,
                       "scheduled_visit_at": result["scheduled_visit_at"],
                       "language": result.get("language", "english")})

def same_origin(origin, host):
    return bool(origin and urlparse(origin).netloc == host)


@app.get("/api/session")
async def get_session(request: Request, response: Response):
    session_id = request.cookies.get(COOKIE, "")
    if not SESSION_PATTERN.fullmatch(session_id):
        session_id = uuid4().hex
        response.set_cookie(COOKIE, session_id, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https", max_age=60 * 60 * 24 * 365)
    runtime = browser_session(session_id)
    state = await asyncio.to_thread(load_state, config.AGENT_STATE_FILE, session_id)
    history = []
    for message in state.get("messages", []):
        if any("functionCall" in part for part in message.get("parts", [])):
            continue
        text = "".join(part.get("text", "") for part in message.get("parts", []) if not part.get("thought")).strip()
        if text:
            history.append({"role": "user" if message["role"] == "user" else "assistant", "text": text})
    response.headers["Cache-Control"] = "no-store"
    return {"greeting": GREETING, "messages": history, "busy": runtime.busy}


@app.post("/api/session/reset")
async def reset_session(request: Request):
    if request.headers.get("origin") and not same_origin(request.headers["origin"], request.headers.get("host")):
        raise HTTPException(403, "Origin not allowed.")
    session = browser_session(request.cookies.get(COOKIE))
    if session.busy:
        raise HTTPException(409, "Please finish the current message or visit form first.")
    await asyncio.to_thread(llm.reset_memory, session.session_id)
    return {"greeting": GREETING}


async def run_chat(session, message):
    interaction = WebInteraction(session, asyncio.get_running_loop())

    def run():
        with use_interaction(interaction):
            return llm.reply(message, session_id=session.session_id)

    try:
        answer = await asyncio.to_thread(run)
        await session.broadcast({"type": "assistant", "text": answer})
    except Exception as error:
        logger.error("Agent request failed: %s", type(error).__name__)
        language = llm._conversation_language([{"role": "user", "parts": [{"text": message}]}])
        text = ("Main abhi jawab poora nahi kar paaya. Please dobara try kijiye."
                if language == "hinglish" else "I couldn't finish that answer. Please try again.")
        await session.broadcast({"type": "error", "message": text})
    finally:
        session.busy = False
        await session.broadcast({"type": "ready", "busy": False})


@app.websocket("/api/chat")
async def chat(socket: WebSocket):
    if not same_origin(socket.headers.get("origin"), socket.headers.get("host")):
        await socket.close(code=1008)
        return
    try:
        session = browser_session(socket.cookies.get(COOKIE))
    except HTTPException:
        await socket.close(code=1008)
        return
    await socket.accept()
    session.sockets.add(socket)
    await socket.send_json({"type": "ready", "busy": session.busy})
    if session.pending:
        await socket.send_json(session.pending)
    try:
        while True:
            try:
                data = await socket.receive_json()
                if not isinstance(data, dict):
                    raise ValueError("Expected an object")
                if data.get("type") == "chat":
                    item = ChatMessage.model_validate(data)
                    if session.busy:
                        await socket.send_json({"type": "error", "message": "Please finish your current request first."})
                        continue
                    message = item.message.strip()
                    if not message:
                        raise ValueError("Empty message")
                    session.busy = True
                    await session.broadcast({"type": "user", "text": message})
                    await session.broadcast({"type": "ready", "busy": True})
                    session.task = asyncio.create_task(run_chat(session, message))
                elif data.get("type") == "visit_form_response":
                    item = FormResponse.model_validate(data)
                    with session.lock:
                        if not session.pending or item.request_id != session.pending["request_id"]:
                            raise ValueError("Expired form")
                        session.form_answers.put_nowait(item.model_dump())
                        session.pending = None
                else:
                    raise ValueError("Unknown message")
            except (ValidationError, ValueError, queue.Full):
                await socket.send_json({"type": "error", "message": "Please check your message or form details and try again."})
                await socket.send_json({"type": "ready", "busy": session.busy})
    except WebSocketDisconnect:
        pass
    finally:
        session.sockets.discard(socket)


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html", headers={"Cache-Control": "no-store"})


app.mount("/static", StaticFiles(directory=FRONTEND), name="frontend")
