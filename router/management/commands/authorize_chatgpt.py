import base64
import hashlib
import hmac
import secrets
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
from django.core.management.base import BaseCommand, CommandError

from router.chatgpt_plan import (
    ISSUER, PLAN_SCOPE, RESOURCE, TOKEN_ENDPOINT, PlanAuthorizationError,
    read_session, token_fields, write_session,
)

CALLBACK = "/auth/callback"
SCOPES = f"openid profile email offline_access resource.invoke {PLAN_SCOPE}"


class OAuthCallback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        parsed = urlsplit(self.path)
        if parsed.path != CALLBACK:
            self.send_error(404)
            return
        params = parse_qs(parsed.query)
        if not hmac.compare_digest(params.get("state", [""])[0].encode(), self.server.expected_state.encode()):
            self.send_error(400, "Invalid authorization state")
            return
        self.server.authorization = {key: values[0] for key, values in params.items()}
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b"Authorization returned. Check the terminal for the result.")


class Command(BaseCommand):
    help = "Authorize your own ChatGPT subscription in a browser using an OAuth loopback callback."

    def add_arguments(self, parser):
        parser.add_argument("--output", required=True, type=Path, help="Owner-only session file.")
        parser.add_argument("--port", type=int, default=1455)

    def handle(self, *args, output, port, **options):
        try:
            output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            saved = read_session(output) if output.exists() else {}
            self.authorize(output, port, saved)
        except (OSError, httpx.HTTPError, jwt.PyJWTError, PlanAuthorizationError, ValueError, KeyError):
            raise CommandError("ChatGPT authorization failed. Check browser consent and try again.") from None
        self.stdout.write(self.style.SUCCESS("ChatGPT plan session saved. Keep this file private."))

    def authorize(self, output, port, saved):
        if not 1 <= port <= 65535:
            raise CommandError("Choose a callback port between 1 and 65535.")
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        redirect = f"http://127.0.0.1:{port}{CALLBACK}"
        host_file = output.with_suffix(".host-id.json")
        if host_file.exists():
            host_id = read_session(host_file)["host_id"]
        else:
            host_id = saved.get("host_id") or f"urn:uuid:{uuid.uuid4()}"
            write_session(host_file, {"host_id": host_id})
        client = saved.get("client_id")
        parameters = {
            "client_id": client or "dynamic_agent_client", "ext_agent_host_id": host_id,
            "response_type": "code", "redirect_uri": redirect, "scope": SCOPES, "resource": RESOURCE,
            "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256",
        }
        if not client:
            parameters["agent_name_hint"] = "CPS3740 LLM Router"
        with HTTPServer(("127.0.0.1", port), OAuthCallback) as listener:
            listener.expected_state = state
            listener.authorization = None
            listener.timeout = 1
            self.stdout.write(f"Open in your browser:\n{ISSUER}/api/accounts/authorize?{urlencode(parameters)}")
            self.stdout.flush()
            deadline = time.monotonic() + 300
            while listener.authorization is None and time.monotonic() < deadline:
                listener.handle_request()
            callback = listener.authorization or {}
        if not callback.get("code"):
            raise CommandError("ChatGPT authorization was declined or timed out.")
        issued = callback.get("client_id", client)
        if not issued or (client and issued != client) or not issued.startswith("oaiapp_"):
            raise CommandError("ChatGPT returned an unexpected OAuth client identifier.")
        response = httpx.post(TOKEN_ENDPOINT, data={
            "grant_type": "authorization_code", "client_id": issued, "code": callback["code"],
            "code_verifier": verifier, "redirect_uri": redirect, "resource": RESOURCE,
        }, timeout=20, trust_env=False)
        response.raise_for_status()
        reply = response.json()
        discovery = httpx.get(f"{ISSUER}/.well-known/openid-configuration", timeout=15, trust_env=False)
        discovery.raise_for_status()
        jwks_uri = discovery.json()["jwks_uri"]
        if urlsplit(jwks_uri).scheme != "https" or urlsplit(jwks_uri).hostname != "auth.openai.com":
            raise PlanAuthorizationError("Unexpected OpenAI keyset location.")
        signing_key = jwt.PyJWKClient(jwks_uri, timeout=15).get_signing_key_from_jwt(reply["id_token"])
        claims = jwt.decode(
            reply["id_token"], key=signing_key.key, algorithms=["RS256"],
            issuer=ISSUER, audience=issued, options={"require": ["exp", "sub", "nonce"]},
        )
        if claims["nonce"] != nonce or (saved and claims["sub"] != saved["subject"]):
            raise PlanAuthorizationError("Could not verify the selected ChatGPT account.")
        session = token_fields(reply, {
            "subject": claims["sub"], "client_id": issued, "host_id": host_id,
        })
        write_session(output, session)
