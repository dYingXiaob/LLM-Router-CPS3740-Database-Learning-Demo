import re
import uuid
from decimal import Decimal

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import F, Q


class UserManager(BaseUserManager):
    def create_user(self, username, password=None, **fields):
        user = self.model(username=self.model.normalize_username(username), **fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, username, password=None, **fields):
        return self.create_user(username, password, **{**fields, "role": User.Role.ADMIN})


class User(AbstractBaseUser):
    class Role(models.TextChoices):
        USER = "user", "普通用户"
        ADMIN = "admin", "管理员"

    username = models.CharField(
        "用户名", max_length=150, unique=True, validators=[UnicodeUsernameValidator()],
    )
    role = models.CharField("角色", max_length=10, choices=Role, default=Role.USER)
    is_active = models.BooleanField("已启用", default=True)
    created_at = models.DateTimeField("注册时间", auto_now_add=True)
    USERNAME_FIELD = "username"
    objects = UserManager()

    class Meta:
        db_table = "router_users"
        constraints = [
            models.CheckConstraint(condition=Q(role__in=["user", "admin"]), name="user_valid_role"),
            models.CheckConstraint(condition=~Q(username=""), name="user_username_nonempty"),
        ]

    @property
    def is_staff(self):
        return self.role == self.Role.ADMIN

    def __str__(self):
        return self.username


class Model(models.Model):
    slug = models.CharField(
        "模型标识", max_length=100, unique=True,
        validators=[RegexValidator(r"\A[A-Za-z0-9][A-Za-z0-9._:-]*\Z", "请输入有效的模型标识。")],
    )
    enabled = models.BooleanField("已启用", default=True)
    input_rate = models.DecimalField("输入费率 / 百万 Token", max_digits=12, decimal_places=6)
    output_rate = models.DecimalField("输出费率 / 百万 Token", max_digits=12, decimal_places=6)

    class Meta:
        db_table = "router_models"
        constraints = [
            models.CheckConstraint(condition=~Q(slug=""), name="model_slug_nonempty"),
            models.CheckConstraint(
                condition=Q(input_rate__gte=0, output_rate__gte=0), name="model_rates_nonnegative",
            ),
        ]

    def __str__(self):
        return self.slug


credential_pattern = re.compile(r"\AOPENAI_[A-Z0-9_]*API_KEY\Z|\AOPENAI_API_KEY\Z")


class Upstream(models.Model):
    class Kind(models.TextChoices):
        OPENAI = "openai", "真实上游"
        MOCK = "mock", "模拟上游"
        CHATGPT = "chatgpt", "ChatGPT 订阅"

    class Scenario(models.TextChoices):
        SUCCESS = "success", "成功"
        TIMEOUT = "timeout", "超时"
        ERROR = "error", "上游报错"
        SLOW = "slow", "慢速流"

    name = models.CharField("名称", max_length=100, unique=True)
    kind = models.CharField("类型", max_length=10, choices=Kind)
    enabled = models.BooleanField("已启用", default=True)
    selected = models.PositiveSmallIntegerField("当前上游", null=True, default=None, unique=True, editable=False)
    credential_env = models.CharField(
        "凭证环境变量", max_length=100, blank=True,
        validators=[RegexValidator(credential_pattern, "使用 OPENAI_API_KEY 或 OPENAI_<项目>_API_KEY。")],
    )
    scenario = models.CharField("模拟场景", max_length=10, choices=Scenario, default=Scenario.SUCCESS)

    class Meta:
        db_table = "router_upstreams"
        constraints = [
            models.CheckConstraint(condition=~Q(name=""), name="upstream_name_nonempty"),
            models.CheckConstraint(
                condition=(Q(kind="openai", scenario="success") & ~Q(credential_env=""))
                | Q(kind="mock", credential_env="", scenario__in=["success", "timeout", "error", "slow"])
                | Q(kind="chatgpt", credential_env="", scenario="success"),
                name="upstream_valid_config",
            ),
            models.CheckConstraint(
                condition=Q(selected__isnull=True) | Q(selected=1, enabled=True),
                name="upstream_valid_selection",
            ),
        ]

    def __str__(self):
        return self.name


class ApiKey(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "有效"
        REVOKED = "revoked", "已撤销"

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    name = models.CharField("名称", max_length=100)
    prefix = models.CharField("显示前缀", max_length=20, editable=False)
    digest = models.CharField(max_length=64, unique=True, editable=False)
    status = models.CharField("状态", max_length=10, choices=Status, default=Status.ACTIVE)
    created_at = models.DateTimeField("签发时间", auto_now_add=True)
    revoked_at = models.DateTimeField("撤销时间", null=True, editable=False)

    class Meta:
        db_table = "router_api_keys"
        constraints = [
            models.CheckConstraint(condition=~Q(name="") & ~Q(prefix=""), name="api_key_names_nonempty"),
            models.CheckConstraint(
                condition=Q(status="active", revoked_at__isnull=True) | Q(status="revoked"),
                name="api_key_valid_status",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.prefix}…)"


class AccessLog(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "转发中"
        SUCCESS = "success", "成功"
        TIMEOUT = "timeout", "超时"
        UPSTREAM_ERROR = "upstream_error", "上游报错"
        DISCONNECTED = "disconnected", "客户端断开"

    request_id = models.UUIDField("请求编号", default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.PROTECT)
    api_key = models.ForeignKey(ApiKey, on_delete=models.PROTECT)
    model = models.ForeignKey(Model, on_delete=models.PROTECT)
    upstream = models.ForeignKey(Upstream, on_delete=models.PROTECT)
    source = models.CharField("用量来源", max_length=10, choices=Upstream.Kind)
    requested_at = models.DateTimeField("请求时间", auto_now_add=True)
    status = models.CharField("状态", max_length=16, choices=Status, default=Status.PENDING)
    elapsed_ms = models.PositiveIntegerField("耗时 (ms)", null=True)
    input_tokens = models.PositiveIntegerField("输入 Token", null=True)
    output_tokens = models.PositiveIntegerField("输出 Token", null=True)
    cached_tokens = models.PositiveIntegerField("缓存输入 Token", null=True)

    class Meta:
        db_table = "router_access_logs"
        indexes = [
            models.Index(fields=["requested_at", "status"], name="log_time_status_idx"),
            models.Index(fields=["user", "requested_at"], name="log_user_time_idx"),
            models.Index(fields=["model", "requested_at"], name="log_model_time_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(source__in=["openai", "mock", "chatgpt"]), name="log_valid_source"),
            models.CheckConstraint(
                condition=Q(status="pending", elapsed_ms__isnull=True)
                | Q(status__in=["success", "timeout", "upstream_error", "disconnected"], elapsed_ms__isnull=False),
                name="log_status_elapsed_match",
            ),
            models.CheckConstraint(
                condition=Q(cached_tokens__isnull=True)
                | Q(input_tokens__isnull=False, cached_tokens__lte=F("input_tokens")),
                name="log_cached_within_input",
            ),
        ]

    @property
    def billed_costs(self):
        bill = getattr(self, "bill", None)
        if bill is None:
            return None, None, None
        input_cost = bill.input_tokens * bill.input_rate / 1_000_000
        output_cost = bill.output_tokens * bill.output_rate / 1_000_000
        return input_cost, output_cost, bill.amount


class Bill(models.Model):
    log = models.OneToOneField(AccessLog, on_delete=models.PROTECT)
    input_rate = models.DecimalField("输入费率 / 百万 Token", max_digits=12, decimal_places=6)
    output_rate = models.DecimalField("输出费率 / 百万 Token", max_digits=12, decimal_places=6)
    input_tokens = models.PositiveIntegerField("输入 Token")
    output_tokens = models.PositiveIntegerField("输出 Token")
    amount = models.DecimalField("模拟金额 (USD)", max_digits=28, decimal_places=12)
    settled_at = models.DateTimeField("结算时间", auto_now_add=True)

    class Meta:
        db_table = "router_bills"
        constraints = [
            models.CheckConstraint(
                condition=Q(input_rate__gte=0, output_rate__gte=0, amount__gte=Decimal(0)),
                name="bill_nonnegative",
            ),
        ]
