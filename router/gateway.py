import asyncio
import hashlib
import json
import os
import secrets
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal

import httpx
from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.exceptions import RequestDataTooBig
from django.db import OperationalError, close_old_connections, connection, transaction
from django.http import JsonResponse, StreamingHttpResponse
from django.views.decorators.csrf import csrf_exempt

from .chatgpt_plan import PlanAuthorizationError, get_access_token, text_stream_payload
from .models import AccessLog, ApiKey, Bill, Model, Upstream, User, credential_pattern

OPENAI_RESPONSES = "https://api.openai.com/v1/responses"
TOKEN_LIMIT = 2**31 - 1
MYSQL_DISCONNECT_CODES = {2006, 2013, 4031}


def key_digest(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


def issue_key(user, name):
    secret = "llmr_" + secrets.token_urlsafe(32)
    key = ApiKey.objects.create(user=user, name=name, prefix=secret[:13], digest=key_digest(secret))
    return key, secret


class ApiProblem(Exception):
    def __init__(self, status, code, message):
        self.status = status
        self.code = code
        self.message = message

    def data(self):
        return {"error": {"message": self.message, "type": self.code, "code": self.code}}

    def response(self):
        return JsonResponse(self.data(), status=self.status, headers={"Cache-Control": "no-store"})


UNAUTHORIZED = (401, "invalid_api_key", "Provide an active router API key.")
UPSTREAM_ERROR = (502, "upstream_error", "The upstream did not complete the request.")
UPSTREAM_TIMEOUT = (504, "upstream_timeout", "The upstream timed out.")


def bearer_digest(request):
    parts = request.headers.get("Authorization", "").split()
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].isascii() or len(parts[1]) > 100:
        raise ApiProblem(*UNAUTHORIZED)
    return key_digest(parts[1])


@dataclass
class Usage:
    input: int | None = None
    output: int | None = None
    cached: int | None = None

    @staticmethod
    def token(data, name):
        value = data.get(name)
        return value if type(value) is int and 0 <= value <= TOKEN_LIMIT else None

    @classmethod
    def read(cls, data):
        if not isinstance(data, dict):
            return None
        input_tokens = cls.token(data, "input_tokens")
        output_tokens = cls.token(data, "output_tokens")
        details = data.get("input_tokens_details")
        cached = cls.token(details, "cached_tokens") if isinstance(details, dict) else None
        if cached is not None and (input_tokens is None or cached > input_tokens):
            cached = None
        return cls(input_tokens, output_tokens, cached)


@dataclass
class Call:
    log: AccessLog
    upstream: Upstream
    input_rate: Decimal
    output_rate: Decimal


@transaction.atomic
def accept_call(digest, slug, streaming):
    key = ApiKey.objects.select_for_update().filter(digest=digest, status=ApiKey.Status.ACTIVE).first()
    if key is None:
        raise ApiProblem(*UNAUTHORIZED)
    user = User.objects.select_for_update().get(pk=key.user_id)
    if not user.is_active:
        raise ApiProblem(*UNAUTHORIZED)
    model = Model.objects.select_for_update().filter(slug=slug, enabled=True).first()
    if model is None or model.slug != slug:
        raise ApiProblem(404, "model_not_found", "This model is unavailable.")
    upstream = Upstream.objects.select_for_update().filter(selected=1, enabled=True).first()
    if upstream is not None and upstream.kind == Upstream.Kind.CHATGPT:
        if user.pk != settings.ROUTER_CHATGPT_USER_ID:
            upstream = Upstream.objects.select_for_update().filter(
                kind=Upstream.Kind.MOCK, enabled=True,
            ).order_by("pk").first()
        elif not streaming:
            raise ApiProblem(400, "stream_required", "Set stream to true for the ChatGPT subscription upstream.")
    if upstream is None:
        raise ApiProblem(503, "upstream_unavailable", "No upstream is selected.")
    log = AccessLog.objects.create(user=user, api_key=key, model=model, upstream=upstream, source=upstream.kind)
    return Call(log, upstream, model.input_rate, model.output_rate)


@transaction.atomic
def finish_call(call, status, elapsed, usage):
    updated = AccessLog.objects.filter(pk=call.log.pk, status=AccessLog.Status.PENDING).update(
        status=status, elapsed_ms=elapsed, input_tokens=usage.input,
        output_tokens=usage.output, cached_tokens=usage.cached,
    )
    if updated and usage.input is not None and usage.output is not None:
        Bill.objects.create(
            log=call.log, input_rate=call.input_rate, output_rate=call.output_rate,
            input_tokens=usage.input, output_tokens=usage.output,
            amount=(usage.input * call.input_rate + usage.output * call.output_rate) / 1_000_000,
        )


def save_call_result(call, status, elapsed, usage):
    # This worker runs after Django's request connection cleanup.
    close_old_connections()
    for attempt in range(2):
        try:
            return finish_call(call, status, elapsed, usage)
        except OperationalError as error:
            if (
                attempt
                or connection.vendor != "mysql"
                or not error.args
                or error.args[0] not in MYSQL_DISCONNECT_CODES
            ):
                raise
        finally:
            connection.close()


class Exchange:
    def __init__(self):
        self.started = time.monotonic()
        self.acceptance = None
        self.stream = None
        self.status = AccessLog.Status.UPSTREAM_ERROR
        self.usage = Usage()
        self.disconnected = False
        self.sent = False

    def record_usage(self, data):
        usage = Usage.read(data)
        if usage and (usage.input is not None or usage.output is not None):
            self.usage = usage

    async def finish(self):
        elapsed = min(round((time.monotonic() - self.started) * 1000), TOKEN_LIMIT)
        if self.stream is not None:
            await self.stream.aclose()
        if self.acceptance is None:
            return
        try:
            call = await self.acceptance
        except ApiProblem:
            return
        status = AccessLog.Status.DISCONNECTED if self.disconnected and not self.sent else self.status
        await sync_to_async(save_call_result)(call, status, elapsed, self.usage)


class GatewayLifecycle:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] not in {"/v1/responses", "/v1/responses/"}:
            await self.app(scope, receive, send)
            return
        exchange = Exchange()
        scope["router_exchange"] = exchange

        async def track_receive():
            event = await receive()
            if event["type"] == "http.disconnect":
                exchange.disconnected = True
            return event

        async def track_send(event):
            try:
                await send(event)
            except OSError:
                exchange.disconnected = True
                raise
            if event["type"] == "http.response.body" and not event.get("more_body", False):
                exchange.sent = not exchange.disconnected

        try:
            await self.app(scope, track_receive, track_send)
        finally:
            await exchange.finish()


def response_headers(call):
    return {
        "X-Request-ID": str(call.log.request_id),
        "Cache-Control": "no-store",
    }


def read_payload(request):
    if request.content_type != "application/json":
        raise ApiProblem(415, "unsupported_media_type", "Send an application/json request.")
    try:
        body = json.loads(request.body)
    except RequestDataTooBig:
        raise ApiProblem(413, "request_too_large", "The request exceeds 2 MiB.") from None
    except (ValueError, RecursionError):
        raise ApiProblem(400, "invalid_json", "Send a valid JSON object.") from None
    if not isinstance(body, dict):
        raise ApiProblem(400, "invalid_request", "Send a JSON object.")
    if not isinstance(body.get("model"), str) or not 1 <= len(body["model"]) <= 100:
        raise ApiProblem(400, "invalid_model", "Specify a model identifier.")
    if type(body.get("stream", False)) is not bool:
        raise ApiProblem(400, "invalid_stream", "The stream field must be a boolean.")
    if body.get("previous_response_id") or body.get("conversation") or body.get("background"):
        raise ApiProblem(400, "unsupported_request", "Send the conversation in input with background disabled.")
    body["store"] = False
    return body


@csrf_exempt
async def responses(request):
    if request.method != "POST":
        return ApiProblem(405, "method_not_allowed", "Use POST.").response()
    exchange = request.scope["router_exchange"]
    try:
        digest = bearer_digest(request)
        payload = read_payload(request)
        exchange.acceptance = asyncio.create_task(sync_to_async(accept_call)(digest, payload["model"], payload.get("stream", False)))
        call = await asyncio.shield(exchange.acceptance)
    except ApiProblem as error:
        return error.response()
    if payload.get("stream"):
        exchange.stream = stream_response(exchange, call.upstream, payload)
        return StreamingHttpResponse(
            exchange.stream, content_type="text/event-stream",
            headers={**response_headers(call), "X-Accel-Buffering": "no"},
        )
    try:
        data = await json_response(call.upstream, payload)
        exchange.record_usage(data.get("usage"))
        exchange.status = status_for_response(data)
        result = JsonResponse(data)
    except (ApiProblem, httpx.HTTPError, TimeoutError, ValueError) as error:
        result = upstream_problem(exchange, error).response()
    for header, value in response_headers(call).items():
        result[header] = value
    return result


async def upstream_models(request):
    if request.method != "GET":
        return ApiProblem(405, "method_not_allowed", "Use GET.").response()
    try:
        digest = bearer_digest(request)
        if not await ApiKey.objects.filter(
            digest=digest, status=ApiKey.Status.ACTIVE, user__is_active=True,
        ).aexists():
            raise ApiProblem(*UNAUTHORIZED)
    except ApiProblem as error:
        return error.response()
    models = [
        {"id": slug, "object": "model", "created": 0, "owned_by": "router"}
        async for slug in Model.objects.filter(enabled=True).order_by("slug").values_list("slug", flat=True)
    ]
    return JsonResponse({"object": "list", "data": models}, headers={"Cache-Control": "no-store"})


def status_for_response(data):
    return AccessLog.Status.SUCCESS if data.get("status") == "completed" else AccessLog.Status.UPSTREAM_ERROR


def upstream_problem(exchange, error):
    if isinstance(error, (httpx.TimeoutException, TimeoutError)) or (
        isinstance(error, ApiProblem) and error.status == 504
    ):
        exchange.status = AccessLog.Status.TIMEOUT
        return ApiProblem(*UPSTREAM_TIMEOUT)
    exchange.status = AccessLog.Status.UPSTREAM_ERROR
    return ApiProblem(*UPSTREAM_ERROR)


def openai_headers(upstream):
    value = os.getenv(upstream.credential_env) if credential_pattern.fullmatch(upstream.credential_env) else None
    if not value:
        raise ApiProblem(*UPSTREAM_ERROR)
    return {"Authorization": f"Bearer {value}"}


def confirm_upstream_status(response):
    if response.status_code in {408, 504}:
        raise ApiProblem(*UPSTREAM_TIMEOUT)
    response.raise_for_status()


async def json_response(upstream, payload):
    if upstream.kind == Upstream.Kind.MOCK:
        await simulate_failure(upstream.scenario)
        if upstream.scenario == Upstream.Scenario.SLOW:
            await asyncio.sleep(8)
        return mock_response(payload["model"])
    async with httpx.AsyncClient(timeout=settings.ROUTER_UPSTREAM_TIMEOUT, trust_env=False) as client:
        result = await client.post(OPENAI_RESPONSES, headers=openai_headers(upstream), json=payload)
        confirm_upstream_status(result)
        data = result.json()
        if not isinstance(data, dict):
            raise ApiProblem(*UPSTREAM_ERROR)
        return data


async def stream_response(exchange, upstream, payload):
    try:
        if upstream.kind == Upstream.Kind.MOCK:
            async for frame in mock_events(exchange, upstream.scenario, payload["model"]):
                yield frame
        else:
            if upstream.kind == Upstream.Kind.CHATGPT:
                payload = text_stream_payload(payload)
                token = await sync_to_async(get_access_token, thread_sensitive=False)(
                    settings.ROUTER_CHATGPT_SESSION_FILE,
                )
                headers = {"Authorization": f"Bearer {token}"}
            else:
                headers = openai_headers(upstream)
            async with httpx.AsyncClient(timeout=settings.ROUTER_UPSTREAM_TIMEOUT, trust_env=False) as client:
                async with client.stream(
                    "POST", OPENAI_RESPONSES, headers=headers, json=payload,
                ) as response:
                    confirm_upstream_status(response)
                    content_type = response.headers.get("Content-Type")
                    if content_type is None and upstream.kind == Upstream.Kind.CHATGPT:
                        # The subscription endpoint can send SSE without a Content-Type header.
                        content_type = "text/event-stream"
                    if (content_type or "").split(";")[0].strip().lower() != "text/event-stream":
                        raise ApiProblem(*UPSTREAM_ERROR)
                    async for frame, data in read_sse(response):
                        kind = data.get("type") if data else None
                        if kind in {"response.completed", "response.failed", "response.incomplete"}:
                            record = data.get("response")
                            if isinstance(record, dict):
                                exchange.record_usage(record.get("usage"))
                            exchange.status = (
                                AccessLog.Status.SUCCESS if kind == "response.completed"
                                else AccessLog.Status.UPSTREAM_ERROR
                            )
                            yield frame
                            return
                        yield frame
                        if kind == "error":
                            return
                    raise ApiProblem(*UPSTREAM_ERROR)
    except (ApiProblem, PlanAuthorizationError, httpx.HTTPError, TimeoutError, ValueError, OSError, KeyError) as error:
        problem = upstream_problem(exchange, error)
        yield sse("error", {"type": "error", "sequence_number": 0,
                            "code": problem.code, "message": problem.message, "param": None})


async def read_sse(response):
    lines, data_lines = [], []
    async for line in response.aiter_lines():
        if not line:
            if lines:
                raw_data = "\n".join(data_lines)
                if raw_data == "[DONE]":
                    return
                data = json.loads(raw_data) if raw_data else None
                yield ("\n".join(lines) + "\n\n").encode(), data if isinstance(data, dict) else None
            lines, data_lines = [], []
        else:
            lines.append(line)
            if line.startswith("data:"):
                data_lines.append(line.removeprefix("data:").removeprefix(" "))


def sse(kind, data):
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()


async def simulate_failure(scenario):
    if scenario == Upstream.Scenario.TIMEOUT:
        await asyncio.wait_for(asyncio.sleep(5), timeout=0.6)
    if scenario == Upstream.Scenario.ERROR:
        raise ApiProblem(*UPSTREAM_ERROR)


MOCK_TEXT = "Hello from the LLM Router mock upstream."


def mock_response(model):
    tag = uuid.uuid4().hex
    return {
        "id": f"resp_{tag}", "object": "response", "created_at": int(time.time()),
        "status": "completed", "model": model, "error": None, "incomplete_details": None,
        "output": [{
            "id": f"msg_{tag}", "type": "message", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": MOCK_TEXT, "annotations": []}],
        }],
        "usage": {
            "input_tokens": 24, "output_tokens": 9, "total_tokens": 33,
            "input_tokens_details": {"cached_tokens": 4}, "output_tokens_details": {"reasoning_tokens": 0},
        },
    }


async def mock_events(exchange, scenario, model):
    await simulate_failure(scenario)
    complete = mock_response(model)
    item = complete["output"][0]
    part = item["content"][0]
    incomplete = {**complete, "status": "in_progress", "output": [], "usage": None}
    item_start = {**item, "status": "in_progress", "content": []}
    location = {"item_id": item["id"], "output_index": 0, "content_index": 0}
    events = [
        ("response.created", {"response": incomplete}),
        ("response.in_progress", {"response": incomplete}),
        ("response.output_item.added", {"output_index": 0, "item": item_start}),
        ("response.content_part.added", {**location, "part": {**part, "text": ""}}),
        ("response.output_text.delta", {**location, "delta": "Hello ", "logprobs": []}),
        ("response.output_text.delta", {**location, "delta": MOCK_TEXT.removeprefix("Hello "), "logprobs": []}),
        ("response.output_text.done", {**location, "text": MOCK_TEXT, "logprobs": []}),
        ("response.content_part.done", {**location, "part": part}),
        ("response.output_item.done", {"output_index": 0, "item": item}),
        ("response.completed", {"response": complete}),
    ]
    for index, (kind, data) in enumerate(events):
        if index == 5:
            await asyncio.sleep(8 if scenario == Upstream.Scenario.SLOW else 0.08)
        if kind == "response.completed":
            exchange.record_usage(complete["usage"])
            exchange.status = AccessLog.Status.SUCCESS
        yield sse(kind, {"type": kind, "sequence_number": index, **data})
