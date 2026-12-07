import fcntl
import json
import os
import tempfile
import time
from pathlib import Path

import httpx

ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
TOKEN_ENDPOINT = f"{ISSUER}/api/accounts/oauth/token"
PLAN_SCOPE = "chatgpt.tokens.use.direct"


class PlanAuthorizationError(Exception):
    pass


def write_session(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(data, output)
            output.flush()
            os.fsync(output.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def read_session(path):
    with path.open() as handle:
        if os.fstat(handle.fileno()).st_mode & 0o077:
            raise PlanAuthorizationError("The session file must have owner-only permissions.")
        return json.load(handle)


def token_fields(reply, saved=None):
    saved = saved or {}
    scope = reply.get("scope")
    scopes = scope.split() if isinstance(scope, str) else saved.get("scopes", [])
    refresh = reply.get("refresh_token") or saved.get("refresh_token")
    access = reply.get("access_token")
    expires = reply.get("expires_in")
    if (PLAN_SCOPE not in scopes or not isinstance(access, str) or not access
            or not isinstance(refresh, str) or not refresh or type(expires) is not int or expires <= 0):
        raise PlanAuthorizationError("ChatGPT plan usage was not granted or the token is invalid.")
    return {**saved, "access_token": access, "refresh_token": refresh, "scopes": scopes,
            "expires_at": int(time.time()) + expires}


def get_access_token(filename):
    if not filename:
        raise PlanAuthorizationError("No ChatGPT session has been configured.")
    path = Path(filename)
    lock = path.with_suffix(".lock")
    with os.fdopen(os.open(lock, os.O_RDWR | os.O_CREAT, 0o600), "r+") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        session = read_session(path)
        if PLAN_SCOPE not in session["scopes"]:
            raise PlanAuthorizationError("ChatGPT plan usage was not granted.")
        if session["expires_at"] > time.time() + 60:
            return session["access_token"]
        response = httpx.post(TOKEN_ENDPOINT, data={
            "grant_type": "refresh_token",
            "client_id": session["client_id"],
            "refresh_token": session["refresh_token"],
            "resource": RESOURCE,
        }, timeout=15, trust_env=False)
        response.raise_for_status()
        session = token_fields(response.json(), session)
        write_session(path, session)
        return session["access_token"]


def text_stream_payload(body):
    # The classroom subscription demo accepts one text conversation over HTTP/SSE.
    raw_input = body.get("input")
    if isinstance(raw_input, str):
        raw_input = [{"role": "user", "content": raw_input}]
    if not isinstance(raw_input, list) or not raw_input:
        raise PlanAuthorizationError("Send a text conversation in input.")
    inputs = [
        {**item, "role": "developer"} if isinstance(item, dict) and item.get("role") == "system" else item
        for item in raw_input
    ]
    payload = {name: body[name] for name in ("model", "instructions", "reasoning", "text") if name in body}
    return {**payload, "input": inputs, "store": False, "stream": True}
