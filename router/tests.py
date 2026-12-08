import json
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from asgiref.sync import async_to_sync
from asgiref.testing import ApplicationCommunicator
from django.db import OperationalError, connection
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from config.asgi import application
from router.chatgpt_plan import PLAN_SCOPE, RESOURCE, TOKEN_ENDPOINT, get_access_token, read_session, write_session
from router.gateway import issue_key, sse
from router.models import AccessLog, Bill, Model, Upstream, User


class GatewayTests(TransactionTestCase):
    def setUp(self):
        self.owner = User.objects.create_user("owner")
        self.member = User.objects.create_user("member")
        _, self.owner_key = issue_key(self.owner, "Owner key")
        _, self.member_key = issue_key(self.member, "Member key")
        self.model = Model.objects.create(slug="demo", input_rate="2", output_rate="14")
        self.mock = Upstream.objects.create(name="Mock", kind=Upstream.Kind.MOCK, selected=1)

    async def send_request(self, key, *, stream=True, disconnect_after_delta=False):
        request = ApplicationCommunicator(application, {
            "type": "http", "method": "POST", "path": "/v1/responses", "http_version": "1.1",
            "query_string": b"", "scheme": "http", "headers": [
                (b"host", b"localhost"), (b"content-type", b"application/json"),
                (b"authorization", f"Bearer {key}".encode()),
            ],
        })
        body = json.dumps({"model": "demo", "input": "Private prompt", "stream": stream}).encode()
        await request.send_input({"type": "http.request", "body": body, "more_body": False})
        start = await request.receive_output(timeout=3)
        wire = bytearray()
        while True:
            event = await request.receive_output(timeout=3)
            wire.extend(event.get("body", b""))
            if disconnect_after_delta and b"response.output_text.delta" in wire:
                await request.send_input({"type": "http.disconnect"})
                break
            if not event.get("more_body"):
                break
        await request.wait(timeout=3)
        return start["status"], bytes(wire)

    def test_mock_stream_saves_usage_after_mysql_disconnect_during_finalization(self):
        create_bill = Bill.objects.create

        def create_after_disconnect(**fields):
            if create.call_count == 1:
                raise OperationalError(4031, "The connection expired while idle.")
            db_connection.close.assert_called_once_with()
            return create_bill(**fields)

        with (
            patch("router.gateway.connection", wraps=connection, vendor="mysql") as db_connection,
            patch.object(Bill.objects, "create", side_effect=create_after_disconnect) as create,
        ):
            status, body = async_to_sync(self.send_request)(self.member_key)

        self.assertEqual(status, 200)
        self.assertIn(b"response.completed", body)
        self.assertEqual(create.call_count, 2)
        self.assertEqual(db_connection.close.call_count, 2)
        log = AccessLog.objects.get()
        self.assertEqual(log.status, AccessLog.Status.SUCCESS)
        self.assertIsNotNone(log.elapsed_ms)
        self.assertEqual((log.input_tokens, log.output_tokens, log.cached_tokens), (24, 9, 4))
        bill = Bill.objects.get()
        self.assertEqual(bill.log_id, log.pk)
        self.assertEqual((bill.input_tokens, bill.output_tokens), (24, 9))

    def test_slow_stream_cancellation_preserves_unknown_usage(self):
        self.mock.scenario = Upstream.Scenario.SLOW
        self.mock.save(update_fields=["scenario"])
        status, _ = async_to_sync(self.send_request)(self.member_key, disconnect_after_delta=True)
        self.assertEqual(status, 200)
        log = AccessLog.objects.get()
        self.assertEqual(log.status, AccessLog.Status.DISCONNECTED)
        self.assertIsNone(log.input_tokens)
        self.assertFalse(Bill.objects.exists())

    def test_personal_subscription_is_only_used_by_its_owner(self):
        self.mock.selected = None
        self.mock.save(update_fields=["selected"])
        Upstream.objects.create(name="Plan", kind=Upstream.Kind.CHATGPT, selected=1)
        with override_settings(ROUTER_CHATGPT_USER_ID=self.owner.pk):
            with patch("router.gateway.get_access_token") as token:
                status, _ = async_to_sync(self.send_request)(self.member_key, stream=False)
            self.assertEqual(status, 200)
            token.assert_not_called()
            self.assertEqual(AccessLog.objects.get().source, Upstream.Kind.MOCK)
            status, _ = async_to_sync(self.send_request)(self.owner_key, stream=False)
            self.assertEqual(status, 400)
            self.assertEqual(AccessLog.objects.count(), 1)

    def test_subscription_sse_uses_reported_usage_and_saves_request_rate(self):
        self.mock.selected = None
        self.mock.save(update_fields=["selected"])
        Upstream.objects.create(name="Plan", kind=Upstream.Kind.CHATGPT, selected=1)
        client_factory = httpx.AsyncClient

        def upstream(request):
            self.assertEqual(request.headers["authorization"], "Bearer consent-token")
            self.assertEqual(str(request.url), "https://api.openai.com/v1/responses")
            self.assertEqual(json.loads(request.content), {
                "model": "demo", "input": [{"role": "user", "content": "Private prompt"}],
                "stream": True, "store": False,
            })
            event = {"type": "response.completed", "response": {"usage": {
                "input_tokens": 24, "output_tokens": 9, "input_tokens_details": {"cached_tokens": 4},
            }}}
            return httpx.Response(200, content=sse("response.completed", event))

        with override_settings(ROUTER_CHATGPT_USER_ID=self.owner.pk):
            with patch("router.gateway.get_access_token", return_value="consent-token"), patch(
                "router.gateway.httpx.AsyncClient",
                side_effect=lambda **kwargs: client_factory(transport=httpx.MockTransport(upstream), **kwargs),
            ):
                status, body = async_to_sync(self.send_request)(self.owner_key)
        self.assertEqual(status, 200)
        self.assertIn(b"response.completed", body)
        log = AccessLog.objects.get()
        self.assertEqual((log.source, log.status, log.cached_tokens), ("chatgpt", "success", 4))
        Model.objects.filter(pk=self.model.pk).update(input_rate=100)
        self.assertEqual(Bill.objects.get().amount, Decimal("0.000174"))
        self.assertEqual(Bill.objects.get().input_rate, Decimal("2"))


class AccessLogPageTests(TestCase):
    def test_costs_use_saved_bill_after_model_rates_change(self):
        user = User.objects.create_user("member")
        key, _ = issue_key(user, "Key")
        model = Model.objects.create(slug="demo", input_rate="30.123456", output_rate="14")
        upstream = Upstream.objects.create(name="Mock", kind=Upstream.Kind.MOCK)
        fields = {
            "user": user, "api_key": key, "model": model, "upstream": upstream, "source": upstream.kind,
            "status": AccessLog.Status.SUCCESS, "elapsed_ms": 10,
        }
        log = AccessLog.objects.create(**fields, input_tokens=1, output_tokens=9, cached_tokens=1)
        Bill.objects.create(
            log=log, input_tokens=1, output_tokens=9, input_rate="30.123456", output_rate="14",
            amount="0.000156123456",
        )
        AccessLog.objects.create(**fields, input_tokens=1, output_tokens=0)
        Model.objects.filter(pk=model.pk).update(input_rate=2, output_rate=3)
        self.client.force_login(user)
        url = reverse("entity", args=["logs"])

        response = self.client.get(url)

        for label in ("输入费用", "输出费用", "总费用"):
            self.assertContains(response, f'<th scope="col" class="align-right">{label}</th>', html=True)
        for amount in ("$0.00003", "$0.00013", "$0.00016"):
            self.assertContains(response, f'<td class="number align-right">{amount}</td>', html=True)
        self.assertContains(response, '<td class="number align-right">未知</td>', count=3, html=True)


class ReportsPageTests(TestCase):
    def test_model_costs_use_saved_bills_and_round_after_summing(self):
        admin = User.objects.create_superuser("admin")
        key, _ = issue_key(admin, "Key")
        model = Model.objects.create(slug="demo", input_rate=100, output_rate=100)
        Model.objects.create(slug="unused", input_rate=100, output_rate=100)
        upstream = Upstream.objects.create(name="Mock", kind=Upstream.Kind.MOCK)
        log_fields = {
            "user": admin, "api_key": key, "model": model, "upstream": upstream, "source": upstream.kind,
            "status": AccessLog.Status.SUCCESS, "elapsed_ms": 10, "input_tokens": 1, "output_tokens": 1,
        }
        for input_rate, output_rate in ((4, 12), (24, 24)):
            Bill.objects.create(
                log=AccessLog.objects.create(**log_fields), input_tokens=1, output_tokens=1,
                input_rate=input_rate, output_rate=output_rate,
                amount=Decimal(input_rate + output_rate) / 1_000_000,
            )
        AccessLog.objects.create(**log_fields)
        self.client.force_login(admin)

        response = self.client.get(reverse("reports"), {"theme": "models"})

        for label in ("输入费用", "输出费用", "总费用"):
            self.assertContains(response, f'<th scope="col" class="align-right">{label}</th>', html=True)
        for amount in ("$0.00003", "$0.00004", "$0.00006"):
            self.assertContains(response, f'<td class="number align-right">{amount}</td>', html=True)
        self.assertContains(response, '<td class="number align-right">$0.00000</td>', count=3, html=True)


class ChatGPTPlanSessionTests(SimpleTestCase):
    def test_expired_session_rotates_credentials_and_reuses_the_replacement(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "session.json"
            write_session(path, {
                "client_id": "oaiapp_test", "subject": "test-user", "host_id": "urn:uuid:local",
                "access_token": "expired", "refresh_token": "original-refresh", "expires_at": 0,
                "scopes": [PLAN_SCOPE],
            })
            response = httpx.Response(
                200, request=httpx.Request("POST", TOKEN_ENDPOINT), json={
                    "access_token": "replacement", "refresh_token": "new-refresh", "expires_in": 3600,
                },
            )
            with patch("router.chatgpt_plan.httpx.post", return_value=response) as post:
                self.assertEqual(get_access_token(path), "replacement")
                self.assertEqual(get_access_token(path), "replacement")
            post.assert_called_once_with(TOKEN_ENDPOINT, data={
                "grant_type": "refresh_token", "client_id": "oaiapp_test",
                "refresh_token": "original-refresh", "resource": RESOURCE,
            }, timeout=15, trust_env=False)
            saved = read_session(path)
            self.assertEqual(saved["refresh_token"], "new-refresh")
            self.assertEqual(saved["scopes"], [PLAN_SCOPE])
