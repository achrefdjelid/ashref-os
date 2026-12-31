"""The person's own account with the service. One press opens the service's page in the browser; there they allow it, and the browser hands a
one-time code to this computer, which is exchanged for the permission itself (OAuth with PKCE). Nothing is typed, copied or chosen.

The permission lies in the keyring, never in the settings or in a log."""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.server
import json
import logging
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("ashref.assistant")
SITE = "https://openrouter.ai"
KEYS = SITE + "/settings/keys"               # where the person sees and withdraws what they have allowed
TRAINING = SITE + "/settings/privacy"
LASTS = 600                                  # seconds; the code is good for ten minutes

PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Ashref OS</title>
<style>:root{{color-scheme:light dark}}body{{font:17px/1.5 system-ui,sans-serif;display:grid;place-content:center;min-height:90vh;margin:0;text-align:center}}h1{{font-size:1.7rem;margin:0 0 .4rem}}p{{margin:0;opacity:.75}}</style>
<h1>{title}</h1><p>{text}</p>"""


class SignInError(Exception):
    """Its text is for the person."""


class Cancelled(SignInError):
    pass


def _schema():
    import gi
    gi.require_version("Secret", "1")
    from gi.repository import Secret
    return Secret, Secret.Schema.new("org.ashrefos.Assistant", Secret.SchemaFlags.NONE, {"provider": Secret.SchemaAttributeType.STRING})


def permission() -> str | None:
    try:
        secret, schema = _schema()
        return secret.password_lookup_sync(schema, {"provider": "openrouter"}, None)
    except Exception as e:  # noqa: BLE001 - no keyring in this session
        log.warning("keyring: %s", e)
        return None


def keep(key: str) -> None:
    secret, schema = _schema()
    secret.password_store_sync(schema, {"provider": "openrouter"}, secret.COLLECTION_DEFAULT, "Ashref OS Assistant", key, None)


def sign_out() -> None:
    """Forgets it on this computer. The entry in the account itself is withdrawn there (KEYS)."""
    secret, schema = _schema()
    for provider in ("openrouter", "anthropic"):                 # the second: a key that the assistant of earlier versions kept
        secret.password_clear_sync(schema, {"provider": provider}, None)


def challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


class SignIn:
    """One attempt. `begin` gives the address for the browser; `finish` waits for the answer on a worker thread."""

    def __init__(self, site: str = SITE):
        self.site, self.verifier, self.state = site, secrets.token_urlsafe(48), secrets.token_urlsafe(24)
        self.path, self.code, self.problem = f"/{secrets.token_urlsafe(9)}", None, None
        self.came, self.stopped = threading.Event(), False
        self.server = None

    def begin(self) -> str:
        attempt = self

        class Answer(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.close_connection = True
                at = urllib.parse.urlsplit(self.path)
                if at.path != attempt.path:
                    self.send_error(404)
                    return
                given = {k: v[0] for k, v in urllib.parse.parse_qs(at.query).items()}
                if not hmac.compare_digest(given.get("state", "").encode(), attempt.state.encode()):         # not the answer to our question
                    return self.say(400, "This link is not for this computer", "Close this page and press Sign in again.")
                if not given.get("code"):
                    attempt.problem = Cancelled("The sign-in was not finished.")
                    self.say(200, "Not signed in", "You can close this page.")
                else:
                    attempt.code = given["code"]
                    self.say(200, "You're signed in", "Your assistant is ready. You can close this page.")
                attempt.came.set()

            def say(self, status, title, text):
                body = PAGE.format(title=title, text=text).encode()
                self.send_response(status)
                for k, v in (("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer")):
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):                    # the address holds the code
                pass
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Answer)
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        back = f"http://localhost:{self.server.server_port}{self.path}"
        return f"{self.site}/auth?" + urllib.parse.urlencode({"callback_url": back, "code_challenge": challenge(self.verifier), "code_challenge_method": "S256", "state": self.state, "key_label": "Ashref OS"})

    def stop(self) -> None:
        self.stopped = True
        self.came.set()

    def finish(self, lasts: float = LASTS) -> str:
        """The permission. SignInError says in words what went wrong."""
        try:
            if not self.came.wait(lasts):
                raise SignInError("Nobody signed in for ten minutes. Press Sign in to try again.")
            if self.stopped:
                raise Cancelled("The sign-in was stopped.")
            if self.problem:
                raise self.problem
            return self.exchange()
        finally:
            time.sleep(0.2)                               # the browser gets the last of its page
            self.server.shutdown()
            self.server.server_close()

    def exchange(self) -> str:
        ask = urllib.request.Request(f"{self.site}/api/v1/auth/keys", json.dumps({"code": self.code, "code_verifier": self.verifier, "code_challenge_method": "S256"}).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(ask, timeout=20) as r:
                key = json.loads(r.read(100_000)).get("key")
        except urllib.error.HTTPError as e:
            log.warning("sign-in refused: %s", e.code)
            raise SignInError("The service did not accept the sign-in. Press Sign in to try again.") from None
        except (OSError, ValueError) as e:
            log.warning("sign-in: %s", type(e).__name__)
            raise SignInError("The internet connection broke off during the sign-in. Press Sign in to try again.") from None
        if not isinstance(key, str) or not key:
            raise SignInError("The service gave no answer. Press Sign in to try again.")
        return key
