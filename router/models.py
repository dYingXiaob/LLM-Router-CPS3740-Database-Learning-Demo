import re
import uuid
from decimal import Decimal

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _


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
        USER = "user", _("Standard user")
        ADMIN = "admin", _("Administrator")

    username = models.CharField(
        _("Username"), max_length=150, unique=True, validators=[UnicodeUsernameValidator()],
    )
    role = models.CharField(_("Role"), max_length=10, choices=Role, default=Role.USER)
    is_active = models.BooleanField(_("Enabled"), default=True)
    created_at = models.DateTimeField(_("Registered at"), auto_now_add=True)
    USERNAME_FIELD = "username"
    objects = UserManager()

    class Meta:
        db_table = "router_users"
        verbose_name = _("User")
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
        _("Model ID"), max_length=100, unique=True,
        validators=[RegexValidator(r"\A[A-Za-z0-9][A-Za-z0-9._:-]*\Z", _("Enter a valid model ID."))],
    )
    enabled = models.BooleanField(_("Enabled"), default=True)
    input_rate = models.DecimalField(_("Input rate per million tokens"), max_digits=12, decimal_places=6)
    output_rate = models.DecimalField(_("Output rate per million tokens"), max_digits=12, decimal_places=6)

    class Meta:
        db_table = "router_models"
        verbose_name = _("Model")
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
        OPENAI = "openai", _("OpenAI API")
        MOCK = "mock", _("Mock")
        CHATGPT = "chatgpt", _("ChatGPT subscription")

    class Scenario(models.TextChoices):
        SUCCESS = "success", _("Success")
        TIMEOUT = "timeout", _("Timeout")
        ERROR = "error", _("Upstream error")
        SLOW = "slow", _("Slow stream")

    name = models.CharField(_("Name"), max_length=100, unique=True)
    kind = models.CharField(_("Type"), max_length=10, choices=Kind)
    enabled = models.BooleanField(_("Enabled"), default=True)
    selected = models.PositiveSmallIntegerField(_("Current upstream"), null=True, default=None, unique=True, editable=False)
    credential_env = models.CharField(
        _("Credential environment variable"), max_length=100, blank=True,
        validators=[RegexValidator(credential_pattern, _("Use OPENAI_API_KEY or OPENAI_<PROJECT>_API_KEY."))],
    )
    scenario = models.CharField(_("Mock scenario"), max_length=10, choices=Scenario, default=Scenario.SUCCESS)

    class Meta:
        db_table = "router_upstreams"
        verbose_name = _("Upstream account")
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
        ACTIVE = "active", _("Active")
        REVOKED = "revoked", _("Revoked")

    user = models.ForeignKey(User, on_delete=models.CASCADE)
    name = models.CharField(_("Name"), max_length=100)
    prefix = models.CharField(_("Key prefix"), max_length=20, editable=False)
    digest = models.CharField(max_length=64, unique=True, editable=False)
    status = models.CharField(_("Status"), max_length=10, choices=Status, default=Status.ACTIVE)
    created_at = models.DateTimeField(_("Issued at"), auto_now_add=True)
    revoked_at = models.DateTimeField(_("Revoked at"), null=True, editable=False)

    class Meta:
        db_table = "router_api_keys"
        verbose_name = _("API key")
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
        PENDING = "pending", _("Forwarding")
        SUCCESS = "success", _("Success")
        TIMEOUT = "timeout", _("Timeout")
        UPSTREAM_ERROR = "upstream_error", _("Upstream error")
        DISCONNECTED = "disconnected", _("Client disconnected")

    request_id = models.UUIDField(_("Request ID"), default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(User, on_delete=models.PROTECT)
    api_key = models.ForeignKey(ApiKey, on_delete=models.PROTECT)
    model = models.ForeignKey(Model, on_delete=models.PROTECT)
    upstream = models.ForeignKey(Upstream, on_delete=models.PROTECT)
    source = models.CharField(_("Usage source"), max_length=10, choices=Upstream.Kind)
    requested_at = models.DateTimeField(_("Requested at"), auto_now_add=True)
    status = models.CharField(_("Status"), max_length=16, choices=Status, default=Status.PENDING)
    elapsed_ms = models.PositiveIntegerField(_("Latency (ms)"), null=True)
    input_tokens = models.PositiveIntegerField(_("Input tokens"), null=True)
    output_tokens = models.PositiveIntegerField(_("Output tokens"), null=True)
    cached_tokens = models.PositiveIntegerField(_("Cached input tokens"), null=True)

    class Meta:
        db_table = "router_access_logs"
        verbose_name = _("Access log")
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
    input_rate = models.DecimalField(_("Input rate per million tokens"), max_digits=12, decimal_places=6)
    output_rate = models.DecimalField(_("Output rate per million tokens"), max_digits=12, decimal_places=6)
    input_tokens = models.PositiveIntegerField(_("Input tokens"))
    output_tokens = models.PositiveIntegerField(_("Output tokens"))
    amount = models.DecimalField(_("Simulated amount (USD)"), max_digits=28, decimal_places=12)
    settled_at = models.DateTimeField(_("Settled at"), auto_now_add=True)

    class Meta:
        db_table = "router_bills"
        verbose_name = _("Simulated bill")
        constraints = [
            models.CheckConstraint(
                condition=Q(input_rate__gte=0, output_rate__gte=0, amount__gte=Decimal(0)),
                name="bill_nonnegative",
            ),
        ]
