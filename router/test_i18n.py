from urllib.parse import urlencode

from django.conf import settings
from django.test import Client, TestCase
from django.urls import reverse

from .gateway import issue_key
from .models import AccessLog, ApiKey, Bill, Model, Upstream, User


class ConsoleLanguageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("demo-admin")
        cls.member = User.objects.create_user("demo-member")
        cls.key, _ = issue_key(cls.member, "Learner key")
        cls.admin_key, _ = issue_key(cls.admin, "Staff key")
        cls.model = Model.objects.create(slug="demo-model", input_rate=2, output_rate=14)
        cls.upstream = Upstream.objects.create(name="课堂 Mock", kind=Upstream.Kind.MOCK)
        cls.log = AccessLog.objects.create(
            user=cls.member, api_key=cls.key, model=cls.model, upstream=cls.upstream,
            source="mock", status="success", elapsed_ms=12, input_tokens=24, output_tokens=9,
        )
        cls.bill = Bill.objects.create(
            log=cls.log, input_tokens=24, output_tokens=9,
            input_rate=2, output_rate=14, amount="0.000174",
        )

    def switch(self, language, destination, **extra):
        response = self.client.post(reverse("set_language"), {"language": language, "next": destination}, **extra)
        self.assertRedirects(response, destination, fetch_redirect_response=False)
        self.assertEqual(response.cookies[settings.LANGUAGE_COOKIE_NAME].value, language)
        self.assertEqual(int(response.cookies[settings.LANGUAGE_COOKIE_NAME]["max-age"]), 365 * 24 * 60 * 60)
        return self.client.get(destination)

    def test_login_fallback_browser_language_and_registration(self):
        for language, title, account, confirm in (
            ("en", "Sign in to the console", "Create an account", "Password confirmation"),
            ("zh-hans", "登录工作台", "创建账号", "密码确认"),
        ):
            with self.subTest(language=language):
                client = Client(headers={"accept-language": language})
                for name, heading in (("login", title), ("register", account)):
                    page = client.get(reverse(name))
                    self.assertContains(page, f'<html lang="{language}">')
                    self.assertContains(page, f"<h1>{heading}</h1>", html=True)
                    self.assertContains(page, "English</button>")
                    self.assertContains(page, "简体中文</button>")
                    if name == "register":
                        self.assertContains(page, confirm)
        page = self.client.get(reverse("login"), headers={"accept-language": "fr"})
        self.assertContains(page, '<html lang="en">')

    def test_switch_both_directions_preserves_page_and_preference(self):
        path = reverse("register") + "?next=%2Fconsole%2Fkeys%2F"
        for lang, heading in (("zh-hans", "创建账号"), ("en", "Create an account")):
            with self.subTest(lang=lang):
                page = self.switch(lang, path)
                self.assertContains(page, f"<h1>{heading}</h1>", html=True)
                for url in (path, reverse("login"), reverse("register")):
                    self.assertContains(self.client.get(url), f'<html lang="{lang}">')

    def test_real_login_logout_and_subsequent_login(self):
        password = "Classroom-Login-938!"
        self.member.set_password(password)
        self.member.save(update_fields=["password"])
        self.switch("zh-hans", reverse("login"))
        for _ in range(2):
            page = self.client.post(reverse("login"), {"username": self.member.username, "password": password}, follow=True)
            self.assertEqual(page.request["PATH_INFO"], reverse("entity", args=["keys"]))
            self.assertContains(page, "我的工作台")
            self.assertContains(page, "普通用户")
            signed_out = self.client.post(reverse("logout"), follow=True)
            self.assertContains(signed_out, "登录工作台")
            self.assertEqual(self.client.cookies[settings.LANGUAGE_COOKIE_NAME].value, "zh-hans")

    def test_filter_search_and_second_page_survive_switch(self):
        self.client.force_login(self.admin)
        for number in range(24):
            Model.objects.create(slug=f"search-demo-{number}", input_rate=1, output_rate=2)
        query = urlencode({"q": "search-demo-", "page": 2})
        path = reverse("entity", args=["models"]) + "?" + query
        for lang, count_label in (("en", "24 records"), ("zh-hans", "共 24 条记录")):
            with self.subTest(lang=lang):
                page = self.switch(lang, path)
                self.assertEqual(page.context["page"].number, 2)
                self.assertEqual(page.context["filter_form"].cleaned_data["q"], "search-demo-")
                self.assertContains(page, count_label)
                self.assertContains(page, f'name="next" value="{path.replace("&", "&amp;")}"')
        logs = reverse("entity", args=["logs"]) + "?source=mock&status=success&end=2026-12-09"
        page = self.switch("en", logs)
        self.assertEqual(page.context["filter_form"].cleaned_data["source"], "mock")
        self.assertEqual(page.context["filter_form"].cleaned_data["status"], "success")
        self.assertEqual(page.context["filter_form"].cleaned_data["end"].isoformat(), "2026-12-09")

    def test_six_lists_details_and_both_reports(self):
        self.client.force_login(self.admin)
        entities = (
            ("users", self.member, "Users", "用户", "User details", "用户详情", "Standard user", "普通用户"),
            ("models", self.model, "Models", "模型", "Model details", "模型详情", "Input rate per million tokens", "输入费率 / 百万 Token"),
            ("upstreams", self.upstream, "Upstream accounts", "上游账号", "Upstream account details", "上游账号详情", "Mock scenario", "模拟场景"),
            ("keys", self.key, "API keys", "API 密钥", "API key details", "API 密钥详情", "Active", "有效"),
            ("logs", self.log, "Access logs", "访问日志", "Access log details", "调用记录详情", "Success", "成功"),
            ("bills", self.bill, "Simulated bills", "模拟账单", "Simulated bill details", "模拟账单详情", "View matching request", "查看对应调用"),
        )
        for i, lang in enumerate(("en", "zh-hans")):
            main = self.switch(lang, reverse("entity", args=["logs"]))
            self.assertContains(main, ("Admin console", "管理控制台")[i])
            self.assertContains(main, ("Administrator", "管理员")[i])
            for section in ("logs", "bills"):
                readonly = self.client.post(reverse("entity", args=[section]), {"action": "remove", "pk": self.log.pk})
                self.assertEqual(readonly.status_code, 403)
            for section, row, *labels in entities:
                with self.subTest(lang=lang, section=section):
                    self.assertContains(main, f'href="{reverse("entity", args=[section])}"')
                    listing = self.client.get(reverse("entity", args=[section]))
                    self.assertContains(listing, f"<h1>{labels[i]}</h1>", html=True)
                    page = self.client.get(reverse("detail", args=[section, row.pk]))
                    self.assertContains(page, f"<h1>{labels[2+i]}</h1>", html=True)
                    self.assertContains(page, labels[4+i])
            for route, names in (("usage-users", ("User Usage", "用户用量")), ("usage-models", ("Model Usage", "模型用量"))):
                with self.subTest(lang=lang, route=route):
                    page = self.client.get(reverse(route))
                    self.assertContains(page, f"<h1>{names[i]}</h1>", html=True)
                    self.assertContains(page, ("Requests", "请求次数")[i])
                    self.assertContains(page, ("Input cost", "输入费用")[i] if route == "usage-models" else ("Simulated amount (USD)", "模拟金额 (USD)")[i])
                    self.assertContains(page, self.model.slug if route == "usage-models" else self.member.username)

    def test_form_validation_and_choice_values(self):
        for i, lang in enumerate(("en", "zh-hans")):
            with self.subTest(lang=lang):
                self.client.logout()
                self.switch(lang, reverse("register"))
                invalid = self.client.post(reverse("register"), {"username": "", "password1": "123", "password2": "456"})
                for labels in (("This field is required.", "这个字段是必填项。"), ("The two password fields didn’t match.", "输入的两个密码不一致。"),
                               ("Your password must contain at least 8 characters.", "你的密码必须包含至少 8 个字符。")):
                    self.assertContains(invalid, labels[i])
                self.client.force_login(self.admin)
                url = reverse("entity", args=["upstreams"])
                form = self.client.get(url, {"mode": "create"})
                self.assertContains(form, ("Credential environment variable", "凭证环境变量")[i])
                self.assertContains(form, f'<option value="slow">{("Slow stream", "慢速流")[i]}</option>', html=True)
                page = self.client.post(url, {"action": "create", "name": "Validation sample", "kind": "mock",
                                              "credential_env": "OPENAI_API_KEY", "scenario": "success", "enabled": "on"})
                self.assertContains(page, ("Leave the credential variable blank for a mock upstream.", "模拟上游的凭证环境变量必须留空。")[i])
                filters = self.client.get(reverse("entity", args=["logs"]), {"start": "2026-12-08", "end": "2026-12-07"})
                self.assertContains(filters, ("End date must be on or after the start date.", "结束日期不能早于开始日期。")[i])
                self.assertContains(filters, f'<option value="upstream_error">{("Upstream error", "上游报错")[i]}</option>', html=True)

    def test_member_ownership_and_staff_only_reports_in_both_languages(self):
        other_log = AccessLog.objects.create(user=self.admin, api_key=self.admin_key, model=self.model,
                                             upstream=self.upstream, source="mock")
        other_bill = Bill.objects.create(log=other_log, input_rate=0, output_rate=0, input_tokens=0, output_tokens=0, amount=0)
        self.client.force_login(self.member)
        for i, lang in enumerate(("en", "zh-hans")):
            with self.subTest(lang=lang):
                page = self.switch(lang, reverse("entity", args=["keys"]))
                self.assertContains(page, ("My workspace", "我的工作台")[i])
                self.assertContains(page, ("Issue a key", "签发密钥")[i])
                self.assertContains(page, self.key.name)
                self.assertNotContains(page, self.admin_key.name)
                for section in ("users", "models", "upstreams"):
                    missing = self.client.get(reverse("entity", args=[section]))
                    self.assertContains(missing, ("Page not found", "找不到页面")[i], status_code=404)
                for route in ("usage-users", "usage-models", "reports"):
                    self.assertNotContains(page, f'href="{reverse(route)}"')
                    denied = self.client.get(reverse(route))
                    self.assertContains(denied, ("Permission denied", "权限不足")[i], status_code=403)
                for section, own, other in (("keys", self.key, self.admin_key), ("logs", self.log, other_log), ("bills", self.bill, other_bill)):
                    self.assertEqual(self.client.get(reverse("detail", args=[section, own.pk])).status_code, 200)
                    self.assertEqual(self.client.get(reverse("detail", args=[section, other.pk])).status_code, 404)
                keys = reverse("entity", args=["keys"])
                self.assertEqual(self.client.post(keys, {"pk": self.admin_key.pk, "action": "revoke"}).status_code, 404)
                self.assertEqual(self.client.post(keys, {"pk": self.key.pk, "action": "edit"}).status_code, 403)

    def test_issuance_receipt_revocation_and_read_once_value(self):
        self.client.force_login(self.member)
        url = reverse("entity", args=["keys"])
        for i, lang in enumerate(("en", "zh-hans")):
            with self.subTest(lang=lang):
                self.switch(lang, url)
                issued = self.client.post(url, {"action": "create", "name": "Console key"})
                secret = issued.context["secret"]
                key = issued.context["key"]
                self.assertContains(issued, ("API key issued", "密钥已签发")[i])
                self.assertContains(issued, secret)
                self.assertIn("no-store", issued["Cache-Control"])
                returned = self.switch(("zh-hans", "en")[i], issued.context["language_next"])
                self.assertNotContains(returned, secret)
                self.assertContains(returned, key.prefix)
                self.switch(lang, url)
                revoked = self.client.post(url, {"action": "revoke", "pk": key.pk}, follow=True)
                self.assertContains(revoked, ("Key revoked.", "密钥已撤销。")[i])
                self.assertEqual(ApiKey.objects.get(pk=key.pk).status, "revoked")
        self.assertEqual(self.client.get(reverse("detail", args=["keys", self.admin_key.pk]) + "?issued=1").status_code, 404)

    def test_invalid_language_redirect_safety_and_csrf(self):
        url = reverse("set_language")
        self.switch("zh-hans", reverse("login"))
        for rejected in ("fr", "", "zh-hant"):
            response = self.client.post(url, {"language": rejected, "next": reverse("login")})
            self.assertContains(response, "不支持此语言。", status_code=400)
            self.assertNotIn(settings.LANGUAGE_COOKIE_NAME, response.cookies)
        self.assertEqual(self.client.get(url, {"language": "en"}).status_code, 405)
        preference = self.client.post(url, {"language": "en"}, headers={"accept": "application/json"})
        self.assertEqual(preference.status_code, 204)
        self.assertEqual(preference.cookies[settings.LANGUAGE_COOKIE_NAME].value, "en")
        for destination in ("https://example.invalid/elsewhere", "//example.invalid/elsewhere"):
            response = self.client.post(url, {"language": "en", "next": destination}, HTTP_REFERER="http://testserver/login/")
            self.assertEqual(response["Location"], "http://testserver/login/")
        protected = Client(enforce_csrf_checks=True)
        self.assertEqual(protected.post(url, {"language": "en"}).status_code, 403)
        protected.get(reverse("login"))
        self.assertEqual(protected.post(url, {"language": "zh-hans", "next": "/login/",
                         "csrfmiddlewaretoken": protected.cookies["csrftoken"].value}).status_code, 302)
