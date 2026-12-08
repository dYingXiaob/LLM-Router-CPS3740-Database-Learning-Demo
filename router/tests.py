import json
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from asgiref.sync import async_to_sync
from asgiref.testing import ApplicationCommunicator
from django.conf import settings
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

    async def send_request(self, key, *, stream=True, disconnect_after_delta=False, language="en", path="/v1/responses"):
        request = ApplicationCommunicator(application, {
            "type": "http", "method": "POST", "path": path, "http_version": "1.1",
            "query_string": b"", "scheme": "http", "headers": [
                (b"host", b"localhost"), (b"content-type", b"application/json"),
                (b"accept-language", language.encode()),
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

    def test_locale_keeps_api_routes_fields_errors_and_sse_events(self):
        self.assertEqual(reverse("responses"), "/v1/responses")
        self.assertEqual(reverse("upstream-models"), "/v1/models")
        for lang in ("en", "zh-hans"):
            with self.subTest(lang=lang):
                headers = {"accept-language": lang, "authorization": f"Bearer {self.member_key}"}
                for path in ("/v1/models", "/v1/models/"):
                    response = self.client.get(path, headers=headers)
                    self.assertEqual(response.json(), {"object": "list", "data": [
                        {"id": "demo", "object": "model", "created": 0, "owned_by": "router"},
                    ]})
                for path in ("/v1/responses", "/v1/responses/"):
                    status, body = async_to_sync(self.send_request)(self.member_key, stream=False, language=lang, path=path)
                    self.assertEqual(status, 200)
                    data = json.loads(body)
                    self.assertEqual((data["object"], data["status"], data["model"]), ("response", "completed", "demo"))
                    self.assertEqual(data["usage"]["total_tokens"], 33)
                    self.assertEqual(data["output"][0]["content"][0]["type"], "output_text")
                status, error = async_to_sync(self.send_request)("", stream=False, language=lang)
                self.assertEqual(status, 401)
                self.assertEqual(json.loads(error), {"error": {"message": "Provide an active router API key.",
                                 "type": "invalid_api_key", "code": "invalid_api_key"}})
                status, wire = async_to_sync(self.send_request)(self.member_key, language=lang)
                self.assertEqual(status, 200)
                self.assertIn(b"event: response.output_text.delta", wire)
                self.assertIn(b"event: response.completed", wire)
                self.assertEqual(self.client.get(f"/{lang}/v1/models", headers=headers).status_code, 404)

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
    def setUp(self):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "zh-hans"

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
    def setUp(self):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "zh-hans"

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

        response = self.client.get(reverse("usage-models"))

        for label in ("输入费用", "输出费用", "总费用"):
            self.assertContains(response, f'<th scope="col" class="align-right">{label}</th>', html=True)
        for amount in ("$0.00003", "$0.00004", "$0.00006"):
            self.assertContains(response, f'<td class="number align-right">{amount}</td>', html=True)
        self.assertContains(response, '<td class="number align-right">$0.00000</td>', count=3, html=True)

    def test_usage_pages_have_separate_sidebar_entries_and_legacy_urls_redirect(self):
        self.client.force_login(User.objects.create_superuser("admin"))
        for theme, title in (("users", "用户用量"), ("models", "模型用量")):
            with self.subTest(theme=theme):
                url = reverse(f"usage-{theme}")
                response = self.client.get(url)
                self.assertContains(response, f"<h1>{title}</h1>", html=True)
                self.assertContains(response, f'href="{url}" aria-current="page"')
                self.assertContains(response, '<div class="nav-label separated">用量分析</div>', html=True)
                self.assertNotContains(response, "统计报表")
                self.assertRedirects(self.client.get(reverse("reports"), {"theme": theme, "page": 2}), f"{url}?page=2")
        self.assertRedirects(self.client.get(reverse("reports")), reverse("usage-users"))
        self.assertEqual(self.client.get(reverse("reports"), {"theme": "unknown"}).status_code, 404)

    def test_usage_pages_remain_staff_only(self):
        self.client.force_login(User.objects.create_user("member"))
        for name in ("usage-users", "usage-models", "reports"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 403)


class DetailUsageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("admin")
        cls.member = User.objects.create_user("member", is_active=False)
        cls.admin_key, _ = issue_key(cls.admin, "Admin key")
        cls.member_key, _ = issue_key(cls.member, "Member key")
        cls.model = Model.objects.create(slug="demo", input_rate=100, output_rate=100)
        cls.other_model = Model.objects.create(slug="alternate", input_rate=100, output_rate=100, enabled=False)
        cls.upstream = Upstream.objects.create(name="Mock", kind=Upstream.Kind.MOCK)

    def setUp(self):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "zh-hans"
        self.client.force_login(self.admin)

    def log(self, key, model, input_tokens=None, output_tokens=None, *, amount=None):
        log = AccessLog.objects.create(
            user=key.user, api_key=key, model=model, upstream=self.upstream, source=self.upstream.kind,
            input_tokens=input_tokens, output_tokens=output_tokens, status=AccessLog.Status.SUCCESS, elapsed_ms=10,
        )
        if amount is not None:
            Bill.objects.create(
                log=log, input_tokens=input_tokens, output_tokens=output_tokens, input_rate=3, output_rate=5,
                amount=amount,
            )
        return log

    def test_each_detail_groups_usage_and_historical_bills_within_its_scope(self):
        self.log(self.admin_key, self.model, 6, 4, amount="0.000038")
        self.log(self.admin_key, self.model, 5, 5, amount="0.000040")
        self.log(self.admin_key, self.other_model, 10)
        self.log(self.member_key, self.model, 25, 5, amount="0.000100")
        self.log(self.member_key, self.other_model, 50, 50)

        user_url = reverse("detail", args=["users", self.admin.pk])
        model_url = reverse("detail", args=["models", self.model.pk])
        user_page = self.client.get(user_url)
        model_page = self.client.get(model_url)

        self.assertEqual(list(user_page.context["usage_page"]), [
            {"related_pk": self.model.pk, "label": "demo", "input_total": 11, "output_total": 9,
             "tokens": 20, "share": Decimal(200) / 3, "cost": Decimal("0.000078")},
            {"related_pk": self.other_model.pk, "label": "alternate", "input_total": 10, "output_total": 0,
             "tokens": 10, "share": Decimal(100) / 3, "cost": Decimal(0)},
        ])
        self.assertEqual(list(model_page.context["usage_page"]), [
            {"related_pk": self.member.pk, "label": "member", "input_total": 25, "output_total": 5,
             "tokens": 30, "share": Decimal(60), "cost": Decimal("0.000100")},
            {"related_pk": self.admin.pk, "label": "admin", "input_total": 11, "output_total": 9,
             "tokens": 20, "share": Decimal(40), "cost": Decimal("0.000078")},
        ])
        self.assertContains(user_page, "按模型统计用量")
        self.assertContains(user_page, f'<a href="{model_url}">demo</a>', html=True)
        self.assertContains(user_page, "66.67%")
        self.assertContains(user_page, "$0.00008")
        self.assertContains(model_page, "按用户统计用量")
        self.assertContains(model_page, f'<a href="{user_url}">admin</a>', html=True)
        self.assertContains(model_page, "60.00%")

    def test_no_usage_and_missing_tokens_are_handled_without_granting_access(self):
        model_url = reverse("detail", args=["models", self.model.pk])
        self.assertContains(self.client.get(model_url), "暂无调用记录。")
        self.log(self.admin_key, self.model)

        response = self.client.get(model_url)
        row, = response.context["usage_page"]
        self.assertEqual((row["tokens"], row["share"], row["cost"]), (0, None, Decimal(0)))
        self.assertContains(response, '<td class="number align-right">—</td>', html=True)

        self.client.force_login(User.objects.create_user("viewer"))
        self.assertEqual(self.client.get(model_url).status_code, 404)
        self.assertEqual(self.client.get(reverse("detail", args=["users", self.admin.pk])).status_code, 404)

    def test_page_two_uses_the_same_total_as_page_one(self):
        for index in range(20):
            model = Model.objects.create(slug=f"model-{index}", input_rate=1, output_rate=1)
            self.log(self.admin_key, model, 5, 0)
        self.log(self.admin_key, self.model, 0, 1)
        self.log(self.admin_key, self.other_model, 0, 0)
        url = reverse("detail", args=["users", self.admin.pk])

        self.assertContains(self.client.get(url), 'href="?page=2"')
        response = self.client.get(url, {"page": 2})
        self.assertEqual([(row["label"], row["tokens"], row["share"]) for row in response.context["usage_page"]], [
            ("demo", 1, Decimal(100) / 101), ("alternate", 0, Decimal(0)),
        ])
        self.assertContains(response, "0.99%")
        self.assertContains(response, "0.00%")

    def test_all_details_load_the_shared_back_link_with_a_list_fallback(self):
        log = self.log(self.admin_key, self.model, 6, 4, amount="0.000038")
        for section, record in (
            ("users", self.admin), ("models", self.model), ("upstreams", self.upstream),
            ("keys", self.admin_key), ("logs", log), ("bills", log.bill),
        ):
            with self.subTest(section=section):
                response = self.client.get(reverse("detail", args=[section, record.pk]))
                fallback = reverse("entity", args=[section])
                self.assertContains(response, f'<a class="back" id="detail-back" href="{fallback}">← 返回上一页</a>', html=True)
                self.assertContains(response, '<script type="module" src="/static/router/detail-back.js"></script>', html=True)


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
