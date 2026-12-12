"""Stateless FastAPI transport with durable sessions and non-blocking visit forms."""

import json
import logging
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator

import config
import llm
from agent_io import use_interaction
from agent_state import load_state, save_state
from business_settings import get_settings
from agent_tools import collect_visit_form, get_available_companies
from image_store import reply_images

from whatsapp.router import router as whatsapp_router

app = FastAPI(title="Metro Mobiles API")
app.include_router(whatsapp_router)
app.add_middleware(CORSMiddleware, allow_origins=config.WEB_ALLOWED_ORIGINS,
                   allow_credentials=True, allow_methods=["GET", "POST"],
                   allow_headers=["Content-Type", "X-Metro-Session"])
COOKIE = "metro_session"
GREETING = "Hi! I'm Metro Mobiles' AI assistant, here to help you find great phones at discounted prices."
logger = logging.getLogger(__name__)
_locks = {}
_locks_guard = threading.Lock()


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=config.WEB_MAX_MESSAGE_CHARS)


class FormResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    consent: bool
    name: str = Field(default="", max_length=150)
    address: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def require_details(self):
        if self.consent and (not self.name.strip() or not self.address.strip()):
            raise ValueError("Name and address are required.")
        return self


def session_id(request, create=False):
    import re
    value = request.headers.get("x-metro-session") or request.cookies.get(COOKIE, "")
    if re.fullmatch(r"[a-f0-9]{32}", value):
        return value
    if create:
        return uuid4().hex
    raise HTTPException(401, "Open the chat page first.")


def check_origin(request):
    origin = request.headers.get("origin")
    if origin and origin not in config.WEB_ALLOWED_ORIGINS and urlparse(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "Origin not allowed.")


@contextmanager
def request_lease(identifier):
    if config.DATA_STORE == "firestore":
        from cloud_store import SessionBusy, session_lease
        try:
            with session_lease(identifier):
                yield
        except SessionBusy:
            raise HTTPException(409, "Please finish the current request first.") from None
    else:
        with _locks_guard:
            lock = _locks.setdefault(identifier, threading.Lock())
        if not lock.acquire(blocking=False):
            raise HTTPException(409, "Please finish the current request first.")
        try:
            yield
        finally:
            lock.release()


class BrowserInteraction:
    """Return a durable form action instead of keeping an instance waiting for input."""

    def collect_visit(self, company, model, language, suggested_at):
        return {"pending": {"request_id": uuid4().hex, "company": company, "model": model,
                            "language": language, "suggested_visit_at": suggested_at,
                            "delay_minutes": get_settings()["visit_delay_minutes"],
                            "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=config.WEB_FORM_TIMEOUT)).isoformat()}}

    def tool_started(self, name):
        pass

    def tool_completed(self, name, result):
        pass


class SubmittedForm(BrowserInteraction):
    def __init__(self, details):
        self.details = details

    def collect_visit(self, company, model, language, suggested_at):
        return dict(self.details.model_dump(), _visit_id=self.details.request_id)


def public_history(state):
    history = []
    for message in state.get("messages", []):
        if any("functionCall" in part for part in message.get("parts", [])):
            continue
        text = "".join(part.get("text", "") for part in message.get("parts", []) if not part.get("thought")).strip()
        if text:
            entry = {"role": "user" if message["role"] == "user" else "assistant", "text": text}
            if message.get("role") == "model" and message.get("images"):
                entry["images"] = message["images"]
            history.append(entry)
    return history


def active_form(state):
    pending = state.get("pending_visit")
    if pending and datetime.fromisoformat(pending["expires_at"]) > datetime.now(timezone.utc):
        return pending
    return None


@app.get("/api/session")
def get_session(request: Request, response: Response):
    identifier = session_id(request, create=True)
    state = load_state(config.AGENT_STATE_FILE, identifier)
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(COOKIE, identifier, httponly=True, samesite="none" if secure else "strict",
                        secure=secure, max_age=60 * 60 * 24 * 365)
    response.headers["Cache-Control"] = "no-store"
    # The opaque header token supports local/separate frontends when third-party cookies are blocked.
    return {"session_token": identifier, "greeting": GREETING, "messages": public_history(state),
            "visit_form": active_form(state), "busy": False}


@app.post("/api/chat")
def chat(item: ChatMessage, request: Request):
    check_origin(request)
    identifier = session_id(request)
    if not item.message.strip():
        raise HTTPException(422, "Please enter a message.")
    with request_lease(identifier), use_interaction(BrowserInteraction()):
        try:
            answer = llm.reply(item.message.strip(), session_id=identifier)
            state = load_state(config.AGENT_STATE_FILE, identifier)
            return {"text": answer, "images": reply_images(state, answer), "visit_form": active_form(state)}
        except HTTPException:
            raise
        except Exception as error:
            logger.error("Agent request failed: %s", type(error).__name__)
            language = llm._conversation_language([{"role": "user", "parts": [{"text": item.message}]}])
            message = "Main abhi jawab poora nahi kar paaya. Please dobara try kijiye." if language == "hinglish" else "I couldn't finish that answer. Please try again."
            raise HTTPException(503, message) from None


@app.post("/api/visits")
def submit_visit(item: FormResponse, request: Request):
    check_origin(request)
    identifier = session_id(request)
    with request_lease(identifier):
        state = load_state(config.AGENT_STATE_FILE, identifier)
        previous = state.get("last_visit_submission") or {}
        if previous.get("request_id") == item.request_id:
            return previous["response"]
        pending = active_form(state)
        if not pending or pending["request_id"] != item.request_id:
            raise HTTPException(410, "This form expired. Please ask to schedule your visit again.")
        language = pending["language"]
        with use_interaction(SubmittedForm(item)):
            result = collect_visit_form(pending["company"], pending["model"], language)
        if result.get("error"):
            raise HTTPException(503, "Your visit could not be saved. Please try again.")
        if result.get("form_saved"):
            from zoneinfo import ZoneInfo
            when = datetime.fromisoformat(result["scheduled_visit_at"]).astimezone(ZoneInfo(config.STORE_TIMEZONE)).strftime("%d %b, %I:%M %p %Z")
            text = (f"Thank you! Mainne aapki Metro Mobile visit {when} ke liye schedule kar di hai. Aapse milkar mujhe khushi hogi. Store par aaiye aur amazing offers explore kijiye!"
                    if language == "hinglish" else f"Thank you! I've scheduled your Metro Mobile visit for {when}. I look forward to seeing you and helping you explore amazing in-store offers.")
        else:
            text = "Koi baat nahi, aap phir bhi Metro Mobile aa sakte hain." if language == "hinglish" else "No problem. You're still welcome to visit Metro Mobile."
        arguments = {"company": pending["company"], "model": pending["model"], "language": language}
        key = json.dumps(["collect_visit_form", arguments], sort_keys=True)
        state.setdefault("tool_memory", {})[key] = {"name": "collect_visit_form", "arguments": arguments,
            "result": result, "saved_at": datetime.now(timezone.utc).isoformat(), "revision": None}
        state.setdefault("messages", []).extend([
            {"role": "user", "parts": [{"text": "Visit form submitted." if item.consent else "Visit form declined."}]},
            {"role": "model", "parts": [{"text": text}]},
        ])
        response = {"text": text, "form_saved": result.get("form_saved", False),
                    "scheduled_visit_at": result.get("scheduled_visit_at"), "language": language}
        state["pending_visit"] = None
        state["last_visit_submission"] = {"request_id": item.request_id, "response": response}
        save_state(config.AGENT_STATE_FILE, identifier, state)
        return response


@app.post("/api/session/reset")
def reset_session(request: Request):
    check_origin(request)
    identifier = session_id(request)
    with request_lease(identifier):
        llm.reset_memory(identifier)
    return {"greeting": GREETING}


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.api_route("/api/images/{image_id}", methods=["GET", "HEAD"])
def product_image(image_id: str, request: Request):
    from image_store import load_bytes
    try:
        data, metadata = load_bytes(image_id)
    except (ValueError, FileNotFoundError):
        raise HTTPException(404, "Product photo unavailable.") from None
    except Exception:
        raise HTTPException(503, "Product photo temporarily unavailable.") from None
    return Response(b"" if request.method == "HEAD" else data, media_type=metadata["mime_type"],
        headers={"Cache-Control": "public, max-age=31536000, immutable", "ETag": '"' + image_id + '"',
                 "X-Content-Type-Options": "nosniff", "Content-Length": str(len(data))})


@app.get("/api/ready")
def readiness():
    try:
        companies = get_available_companies()
        if config.DATA_STORE == "firestore":
            from cloud_store import database
            database().collection("deployment_health").document("readiness").get()
        if not companies:
            raise ValueError("Empty catalog")
        return {"status": "ready", "catalog_companies": len(companies)}
    except Exception as error:
        logger.error("Readiness failed: %s", type(error).__name__)
        raise HTTPException(503, "Backend storage is not ready.") from None


if config.WEB_SERVE_FRONTEND:
    frontend = Path(__file__).resolve().parents[1] / "frontend"

    @app.get("/")
    def index():
        return FileResponse(frontend / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/{asset}")
    def frontend_asset(asset: str):
        if asset not in ("styles.css", "app.js", "config.js"):
            raise HTTPException(404)
        return FileResponse(frontend / asset)

    app.mount("/static", StaticFiles(directory=frontend), name="frontend")
