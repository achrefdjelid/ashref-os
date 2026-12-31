"""The service that answers. Only models that cost nothing are ever asked for, several in a row: when one is busy, the next one answers.

Which ones there are changes from month to month, so the list is asked for once a day. The person never sees it."""
from __future__ import annotations

import http.client
import json
import logging
import re
import socket
import ssl
import time
import urllib.parse
import urllib.request

from ..core import paths
from .account import SITE

log = logging.getLogger("ashref.assistant")
API = SITE + "/api/v1"
# Families that keep to instructions, use tools well and write good Arabic and French, the best first. What is not named here comes after them.
LIKED = [r"z-ai/glm-(?!.*(flash|air))", r"moonshotai/kimi", r"deepseek/", r"qwen/", r"google/gemma-\d+-31b", r"nvidia/nemotron-.*ultra", r"openai/", r"google/gemma", r"nvidia/nemotron-.*super", r"mistralai/", r"z-ai/"]
SEEING = [r"google/gemma-\d+-31b", r"qwen/", r"nvidia/nemotron-.*vl", r"google/gemma", r"moonshotai/"]
KNOWN = {"text": ["z-ai/glm-5.3:free", "google/gemma-4-31b-it:free", "nvidia/nemotron-3-ultra-550b-a55b:free"],       # as of the end of 2026, when the list can't be read
         "image": ["google/gemma-4-31b-it:free", "nvidia/nemotron-3.5-super-vl:free", "google/gemma-4-26b-a4b-it:free"]}
MOST = 3                                     # models asked in a row
FRESH = 86400


class CloudError(Exception):
    """Its text is for the person. `kind`: "signed-out", "limit", "busy", "offline", "consent", "stopped" or "other"."""

    def __init__(self, text: str, kind: str = "other", until: float | None = None):
        super().__init__(text)
        self.kind, self.until = kind, until


def rank(models: list, image: bool, now: float | None = None) -> list[str]:
    """The free ones that can use tools (and see), in the order they are asked."""
    now, found = now or time.time(), []
    for m in models if isinstance(models, list) else []:
        try:
            name, kinds = str(m["id"]), m["architecture"]["input_modalities"]
            ends = m.get("expiration_date")
            if not name.endswith(":free") or name.startswith("~") or "tools" not in m["supported_parameters"] or "text" not in m["architecture"]["output_modalities"]:
                continue
            if image and "image" not in kinds or (m.get("context_length") or 0) < 60_000:
                continue
            if ends and str(ends)[:10] <= time.strftime("%Y-%m-%d", time.gmtime(now)):
                continue
        except (KeyError, TypeError):
            continue
        liked = SEEING if image else LIKED
        place = next((i for i, p in enumerate(liked) if re.match(p, name)), None)
        if place is not None:
            found.append((place, -(m.get("created") or 0), name))
    out, seen = [], set()
    for _p, _c, name in sorted(found):                   # one of each maker first: what keeps one busy often keeps its brothers busy too
        maker = name.split("/")[0]
        if maker not in seen:
            out.append(name)
            seen.add(maker)
    return (out + [n for _p, _c, n in sorted(found) if n not in out])[:MOST]


def models(image: bool = False) -> list[str]:
    kind, store = "image" if image else "text", paths.CACHE / "assistant-models.json"
    try:
        kept = json.loads(store.read_text())
        if time.time() - kept["at"] < FRESH and kept[kind]:
            return list(kept[kind])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        with urllib.request.urlopen(urllib.request.Request(API + "/models", headers={"Accept": "application/json"}), timeout=8) as r:
            there = json.loads(r.read(20_000_000))["data"]
        kept = {"at": time.time(), "text": rank(there, False), "image": rank(there, True)}
        if kept["text"]:
            paths.ensure(store.parent)
            paths.atomic_write(store, json.dumps(kept))
            return kept[kind] or KNOWN[kind]
    except (OSError, ValueError, KeyError, TypeError) as e:
        log.info("list of models: %s", type(e).__name__)
    return KNOWN[kind]


def forget_models() -> None:
    (paths.CACHE / "assistant-models.json").unlink(missing_ok=True)


def problem(code, message: str = "", headers=None) -> CloudError:
    """What an answer that is none means for the person."""
    said, headers = message.casefold(), headers or {}
    if code == 401:
        return CloudError("Your sign-in is no longer valid. Sign in again to go on.", "signed-out")
    if code == 429 or "rate limit" in said:
        until = None
        try:
            until = float(headers.get("X-RateLimit-Reset") or 0) / 1000 or None
        except ValueError:
            pass
        if "per-day" in said or "per day" in said or "daily" in said:
            back = f"at {time.strftime('%H:%M', time.localtime(until))}" if until and 0 < until - time.time() < 90_000 else "tomorrow"
            return CloudError(f"You have used today's free questions. They come back {back}. Commands such as “dark mode” still work.", "limit", until)
        return CloudError("Many people are asking right now. Try again in a minute.", "busy", until)
    if code == 404 and ("policy" in said or "privacy" in said or "guardrail" in said or "training" in said):
        return CloudError("Your account doesn't allow free answers yet. Open its privacy page and allow free models, then ask again.", "consent")
    if code == 402:
        return CloudError("Your account can't be used right now. Open it in the browser to see why.", "consent")
    if code == 403:
        return CloudError("The service won't answer this question.", "other")
    if code == 404:
        forget_models()
    if code in (404, 408, 500, 502, 503, 504, 524):
        return CloudError("The service can't answer right now. Try again in a minute.", "busy")
    return CloudError("The service gave an answer that can't be used. Try again.", "other")


class Line:
    """One question on its way. `stop` breaks it off from another thread."""

    def __init__(self, key: str, api: str = API):
        self.key, self.api, self.conn, self.stopped = key, api, None, False

    def stop(self) -> None:
        self.stopped = True
        if (c := self.conn) and c.sock:
            try:
                c.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def ask(self, messages: list[dict], tools: list[dict], on_text, image: bool = False) -> dict:
        """The next message of the assistant: {"role", "content", "tool_calls"?}. Its text is handed to `on_text` as it comes."""
        at = urllib.parse.urlsplit(self.api)
        body = {"models": models(image), "messages": messages, "stream": True, "max_tokens": 4000, "temperature": 0.4, "reasoning": {"effort": "low", "exclude": True}}
        if tools:
            body |= {"tools": tools, "tool_choice": "auto"}
        try:
            made = http.client.HTTPSConnection(at.hostname, at.port, timeout=90, context=ssl.create_default_context()) if at.scheme == "https" else http.client.HTTPConnection(at.hostname, at.port, timeout=90)
            self.conn = made
            if self.stopped:
                raise CloudError("Stopped.", "stopped")
            made.request("POST", at.path + "/chat/completions", json.dumps(body, ensure_ascii=False).encode(), {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json", "Accept": "text/event-stream"})
            r = made.getresponse()
            if r.status != 200:
                raise problem(r.status, words_of(r.read(100_000)), r.headers)
            return self.read(r, on_text)
        except (OSError, http.client.HTTPException) as e:
            if self.stopped:
                raise CloudError("Stopped.", "stopped") from None
            log.info("line: %s", type(e).__name__)
            if isinstance(e, TimeoutError):
                raise CloudError("The answer is taking too long. Try again.", "busy") from None
            raise CloudError("There is no internet connection. Commands such as “dark mode” still work.", "offline") from None
        finally:
            if self.conn:
                self.conn.close()

    def read(self, lines, on_text) -> dict:
        text, calls, ended, short = [], {}, False, False
        for raw in lines:
            if self.stopped:
                raise CloudError("Stopped.", "stopped")
            if not raw.startswith(b"data:"):               # empty lines and ": still at work"
                continue
            raw = raw[5:].strip()
            if raw == b"[DONE]":
                ended = True
                break
            try:
                piece = json.loads(raw)
            except ValueError:
                continue
            if isinstance(piece.get("error"), dict):
                raise problem(piece["error"].get("code"), str(piece["error"].get("message", "")))
            for choice in piece.get("choices") or []:
                delta = choice.get("delta") or {}
                if isinstance(delta.get("content"), str) and delta["content"]:
                    text.append(delta["content"])
                    on_text(delta["content"])
                for c in delta.get("tool_calls") or []:
                    call = calls.setdefault(c.get("index", 0), {"id": "", "name": "", "arguments": ""})
                    call["id"] = c.get("id") or call["id"]
                    call["name"] = (c.get("function") or {}).get("name") or call["name"]
                    call["arguments"] += (c.get("function") or {}).get("arguments") or ""
                ended = ended or bool(choice.get("finish_reason"))
                short = short or choice.get("finish_reason") == "length"
        if self.stopped:
            raise CloudError("Stopped.", "stopped")
        if not ended:
            raise CloudError("The answer broke off. Try again.", "busy")
        if short and "".join(text).strip():
            text.append("\n\n(The answer was cut short.)")
            on_text(text[-1])
        out = {"role": "assistant", "content": "".join(text)}
        if calls:
            out["tool_calls"] = [{"id": c["id"] or f"call_{i}", "type": "function", "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}} for i, c in sorted(calls.items())]
        return out


def words_of(raw: bytes) -> str:
    try:
        error = json.loads(raw).get("error") or {}
        return " ".join(str(x) for x in (error.get("message", ""), (error.get("metadata") or {}).get("raw", "")) if x)[:2000]
    except (ValueError, AttributeError):
        return ""
