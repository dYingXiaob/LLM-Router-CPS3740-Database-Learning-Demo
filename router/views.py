from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, F, ProtectedError, Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from . import forms
from .gateway import issue_key
from .models import AccessLog, ApiKey, Bill, Model, Upstream, User


@dataclass(frozen=True)
class Entity:
    title: str
    singular: str
    model: type
    headers: tuple
    search: tuple = ()
    create_form: type | None = None
    edit_form: type | None = None
    right_aligned_columns: tuple[int, ...] = ()


ENTITIES = {
    "logs": Entity("访问日志", "调用记录", AccessLog, (
        "请求编号", "用户", "模型", "来源", "状态", "Token 入 / 出", "输入费用", "输出费用", "总费用", "耗时", "请求时间",
    ), right_aligned_columns=(7, 8, 9)),
    "bills": Entity("模拟账单", "模拟账单", Bill, (
        "请求编号", "用户", "模型", "来源", "Token 入 / 出", "模拟金额 (USD)", "结算时间",
    ), right_aligned_columns=(6,)),
    "users": Entity("用户", "用户", User, ("用户名", "角色", "状态", "注册时间"),
                    ("username",), forms.AdminUserCreationForm, forms.UserEditForm),
    "models": Entity("模型", "模型", Model, ("模型标识", "状态", "输入费率 / 百万", "输出费率 / 百万"),
                     ("slug",), forms.ModelForm, forms.ModelForm, right_aligned_columns=(3, 4)),
    "upstreams": Entity("上游账号", "上游账号", Upstream, ("上游名称", "类型", "状态", "模拟场景", "凭证变量"),
                        ("name",), forms.UpstreamForm, forms.UpstreamForm),
    "keys": Entity("API 密钥", "API 密钥", ApiKey, ("名称", "用户", "显示前缀", "状态", "签发时间"),
                   ("name", "prefix", "user__username"), forms.KeyCreationForm, forms.KeyEditForm),
}

ICONS = {
    "logs": "activity", "bills": "receipt", "users": "users", "models": "layers",
    "upstreams": "server", "keys": "key",
}
USAGE_TITLES = {"users": "用户用量", "models": "模型用量"}


class SignIn(LoginView):
    template_name = "router/auth.html"
    redirect_authenticated_user = True

    def get_success_url(self):
        return reverse("home")


@never_cache
@require_http_methods(["GET", "POST"])
def register(request):
    if request.user.is_authenticated:
        return redirect("home")
    form = forms.RegistrationForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            user = form.save()
        except IntegrityError:
            form.add_error("username", "该用户名已被使用。")
        else:
            login(request, user)
            return redirect("home")
    return render(request, "router/auth.html", {"form": form, "registering": True})


@login_required
def home(request):
    return redirect("entity", section="logs" if request.user.is_staff else "keys")


def navigation(user):
    names = ("logs", "bills", "users", "models", "upstreams", "keys") if user.is_staff else ("keys", "logs", "bills")
    return [(name, ENTITIES[name].title, ICONS[name]) for name in names]


def entity_for(request, section):
    entity = ENTITIES.get(section)
    if entity is None or (not request.user.is_staff and section not in {"logs", "bills", "keys"}):
        raise Http404
    return entity


def records_for(request, section, entity):
    records = entity.model.objects.order_by("-pk")
    relations = {
        "logs": ("user", "model", "api_key", "upstream", "bill"),
        "bills": ("log__user", "log__model"),
        "keys": ("user",),
    }
    if section in relations:
        records = records.select_related(*relations[section])
    if not request.user.is_staff:
        records = records.filter(**{"log__user" if section == "bills" else "user": request.user})
    return records


def filter_records(request, section, entity, records):
    if section in {"logs", "bills"}:
        form = forms.RecordFilter(request.GET or None, admin=request.user.is_staff)
        if form.is_valid():
            data = form.cleaned_data
            prefix = "log__" if section == "bills" else ""
            filters = {prefix + key: data[key] for key in ("user", "model", "status", "source") if data.get(key)}
            if data.get("start"):
                filters[prefix + "requested_at__gte"] = timezone.make_aware(datetime.combine(data["start"], time.min))
            if data.get("end") and data["end"] < date.max:
                filters[prefix + "requested_at__lt"] = timezone.make_aware(
                    datetime.combine(data["end"] + timedelta(days=1), time.min),
                )
            records = records.filter(**filters)
    else:
        form = forms.SearchForm(request.GET or None)
        if form.is_valid() and form.cleaned_data["q"]:
            condition = Q()
            for field in entity.search:
                condition |= Q(**{f"{field}__icontains": form.cleaned_data["q"]})
            records = records.filter(condition)
    return form, records


def revoke(key):
    if key.status == ApiKey.Status.ACTIVE:
        key.status = ApiKey.Status.REVOKED
        key.revoked_at = timezone.now()
        key.save(update_fields=["status", "revoked_at"])


def discard(record):
    try:
        with transaction.atomic():
            record.delete()
        return "记录已删除。"
    except (ProtectedError, IntegrityError):
        if isinstance(record, ApiKey):
            revoke(record)
            return "密钥已撤销，历史调用已保留。"
        active_field = "is_active" if isinstance(record, User) else "enabled"
        setattr(record, active_field, False)
        fields = [active_field]
        if isinstance(record, Upstream):
            record.selected = None
            fields.append("selected")
        record.save(update_fields=fields)
        return "记录已停用，历史关联已保留。"


def activate_upstream(pk):
    with transaction.atomic():
        upstreams = list(Upstream.objects.select_for_update().order_by("pk"))
        selected = next((item for item in upstreams if item.pk == pk), None)
        if selected is None:
            raise Http404
        if not selected.enabled:
            return False
        Upstream.objects.filter(selected=1).update(selected=None)
        Upstream.objects.filter(pk=pk).update(selected=1)
        return True


def mutation(request, section, entity, records, data=None):
    action = request.POST.get("action") if data is not None else request.GET.get("mode")
    if action not in {"create", "edit", "remove", "revoke", "activate"}:
        if data is not None:
            raise Http404
        return None, None, None
    if not request.user.is_staff and (section != "keys" or action not in {"create", "revoke"}):
        raise PermissionDenied
    if entity.create_form is None:
        raise PermissionDenied
    if action == "activate" and (section != "upstreams" or data is None):
        raise Http404
    if action == "revoke" and (section != "keys" or data is None):
        raise Http404
    pk = request.POST.get("pk") if data is not None else request.GET.get("pk")
    record = None
    if action != "create":
        if not pk or not pk.isascii() or not pk.isdecimal() or len(pk) > 18:
            raise Http404
        if action == "activate":
            if activate_upstream(int(pk)):
                messages.success(request, "当前上游已切换。")
            else:
                messages.error(request, "停用的上游无法设为当前上游。")
            return None, None, redirect("entity", section=section)
        locked = records
        if data is not None:
            locked = entity.model.objects.filter(pk__in=records.filter(pk=pk).values("pk")).select_for_update()
        record = get_object_or_404(locked, pk=pk)
    if action in {"remove", "revoke"}:
        if record == request.user:
            messages.error(request, "请使用另一个管理员账号管理此账号。")
        elif action == "revoke":
            revoke(record)
            messages.success(request, "密钥已撤销。")
        elif data is not None:
            messages.success(request, discard(record))
        else:
            return record, None, None
        return record, None, redirect("entity", section=section)
    if action == "create":
        form_class = entity.create_form
        if section == "keys" and not request.user.is_staff:
            form_class = forms.PersonalKeyForm
        form = form_class(data)
    else:
        form = entity.edit_form(data, instance=record)
    if data is None or not form.is_valid():
        return record, form, None
    if section == "users" and record == request.user and (
        not form.cleaned_data["is_active"] or form.cleaned_data["role"] != User.Role.ADMIN
    ):
        form.add_error(None, "请使用另一个管理员账号更改此账号的角色或启用状态。")
        return record, form, None
    try:
        with transaction.atomic():
            if action == "create" and section == "keys":
                key, secret = issue_key(form.cleaned_data.get("user", request.user), form.cleaned_data["name"])
                return record, form, render(request, "router/issued.html", {
                    "secret": secret, "key": key, "nav": navigation(request.user), "section": section,
                })
            if action == "edit" and section == "keys" and form.cleaned_data["status"] == ApiKey.Status.REVOKED:
                if form.instance.revoked_at is None:
                    form.instance.revoked_at = timezone.now()
            if action == "edit" and section == "upstreams" and not form.cleaned_data["enabled"]:
                form.instance.selected = None
            form.save()
    except IntegrityError:
        form.add_error(None, "记录与现有数据冲突，请检查后重试。")
        return record, form, None
    messages.success(request, "记录已保存。")
    return record, form, redirect("entity", section=section)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def entity_list(request, section):
    entity = entity_for(request, section)
    base = records_for(request, section, entity)
    if request.method == "POST":
        with transaction.atomic():
            record, edit_form, response = mutation(request, section, entity, base, request.POST)
        mode = request.POST.get("action")
    else:
        record, edit_form, response = mutation(request, section, entity, base)
        mode = request.GET.get("mode")
    if response is not None:
        return response
    filter_form, filtered = filter_records(request, section, entity, base)
    if record is not None and mode in {"edit", "remove"}:
        order = filtered.query.order_by or ("-pk",)
        filtered = (filtered | base.filter(pk=record.pk)).order_by(*order)
    paginator = Paginator(filtered, 20)
    page_number = request.GET.get("page")
    if record is not None and mode in {"edit", "remove"}:
        page_number = filtered.filter(pk__gt=record.pk).count() // paginator.per_page + 1
    page = paginator.get_page(page_number)
    selected = Upstream.objects.filter(selected=1).first() if request.user.is_staff else None
    metrics = None
    if section == "logs":
        metrics = filtered.aggregate(
            requests=Count("pk"), successful=Count("pk", filter=Q(status=AccessLog.Status.SUCCESS)),
            tokens_in=Sum("input_tokens"), tokens_out=Sum("output_tokens"),
        )
        metrics["tokens"] = (metrics["tokens_in"] or 0) + (metrics["tokens_out"] or 0)
    params = request.GET.copy()
    for name in ("mode", "pk", "page"):
        params.pop(name, None)
    context = {
        "nav": navigation(request.user), "section": section, "entity": entity, "page": page,
        "filter_form": filter_form, "edit_form": edit_form, "editing": record, "mode": mode,
        "selected": selected, "metrics": metrics, "query": params.urlencode(),
    }
    return render(request, "router/list.html", context)


def usage_breakdown(logs, related_field, name_field, page_number):
    rows = list(logs.values(related_pk=F(related_field), label=F(name_field)).annotate(
        input_total=Sum("input_tokens", default=0),
        output_total=Sum("output_tokens", default=0),
        cost=Sum("bill__amount", default=0),
    ).annotate(tokens=F("input_total") + F("output_total")).order_by("-tokens", "related_pk"))
    total_tokens = sum(row["tokens"] for row in rows)
    page = Paginator(rows, 20).get_page(page_number)
    for row in page:
        row["share"] = Decimal(row["tokens"]) * 100 / total_tokens if total_tokens else None
    return page


@login_required
@never_cache
def detail(request, section, pk):
    entity = entity_for(request, section)
    record = get_object_or_404(records_for(request, section, entity), pk=pk)
    groups = {
        "users": ("username", "role", "is_active", "created_at", "last_login"),
        "models": ("slug", "enabled", "input_rate", "output_rate"),
        "upstreams": ("name", "kind", "enabled", "scenario", "credential_env"),
        "keys": ("user", "name", "prefix", "status", "created_at", "revoked_at"),
        "logs": ("request_id", "user", "api_key", "model", "upstream", "source", "requested_at",
                 "status", "elapsed_ms", "input_tokens", "output_tokens", "cached_tokens"),
        "bills": ("log", "input_tokens", "output_tokens", "input_rate", "output_rate", "amount", "settled_at"),
    }
    rows = []
    for name in groups[section]:
        field = entity.model._meta.get_field(name)
        display = getattr(record, f"get_{name}_display", None)
        value = display() if display else getattr(record, name)
        if value is None:
            value = "未知" if name.endswith("tokens") else "—"
        elif isinstance(value, bool):
            value = "已启用" if value else "已停用"
        elif isinstance(value, datetime):
            value = timezone.localtime(value).strftime("%Y-%m-%d %H:%M:%S %Z")
        elif name == "log":
            value = value.request_id
        label = {"user": "用户", "api_key": "API 密钥", "model": "模型", "upstream": "上游账号",
                 "log": "请求编号", "last_login": "上次登录"}.get(name, field.verbose_name)
        rows.append((label, value))
    if section == "bills":
        rows[1:1] = [("用户", record.log.user), ("模型", record.log.model), ("用量来源", record.log.get_source_display())]
    bill = getattr(record, "bill", None) if section == "logs" else None
    context = {
        "section": section, "entity": entity, "rows": rows, "record": record,
        "nav": navigation(request.user), "bill": bill,
    }
    if section == "users":
        context.update(
            usage_section="models", usage_title="按模型统计用量", usage_label="模型",
            usage_page=usage_breakdown(
                AccessLog.objects.filter(user=record), "model_id", "model__slug", request.GET.get("page"),
            ),
        )
    elif section == "models":
        context.update(
            usage_section="users", usage_title="按用户统计用量", usage_label="用户",
            usage_page=usage_breakdown(
                AccessLog.objects.filter(model=record), "user_id", "user__username", request.GET.get("page"),
            ),
        )
    return render(request, "router/detail.html", context)


@login_required
@never_cache
def reports(request):
    if not request.user.is_staff:
        raise PermissionDenied
    params = request.GET.copy()
    theme = params.pop("theme", ["users"])[-1]
    if theme not in USAGE_TITLES:
        raise Http404
    return redirect(reverse(f"usage-{theme}", query=params))


@login_required
@never_cache
def usage_report(request, theme):
    if not request.user.is_staff:
        raise PermissionDenied
    source = User if theme == "users" else Model
    rows = source.objects.annotate(
        calls=Count("accesslog"), metered=Count("accesslog__input_tokens"),
        input_total=Sum("accesslog__input_tokens", default=0),
        output_total=Sum("accesslog__output_tokens", default=0),
        cost=Sum("accesslog__bill__amount", default=0),
    )
    if theme == "models":
        rows = rows.annotate(
            input_cost=Sum(
                F("accesslog__bill__input_tokens") * F("accesslog__bill__input_rate"), default=0,
            ) * Decimal("0.000001"),
            output_cost=Sum(
                F("accesslog__bill__output_tokens") * F("accesslog__bill__output_rate"), default=0,
            ) * Decimal("0.000001"),
        )
    rows = Paginator(rows.order_by("-calls", "pk"), 20).get_page(request.GET.get("page"))
    return render(request, "router/reports.html", {
        "nav": navigation(request.user), "section": f"usage-{theme}", "theme": theme,
        "title": USAGE_TITLES[theme], "rows": rows,
    })
