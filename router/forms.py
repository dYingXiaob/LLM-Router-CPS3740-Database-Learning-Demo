from django import forms
from django.contrib.auth.forms import BaseUserCreationForm

from .models import AccessLog, ApiKey, Model, Upstream, User


class RegistrationForm(BaseUserCreationForm):
    class Meta:
        model = User
        fields = ["username"]


class AdminUserCreationForm(BaseUserCreationForm):
    class Meta:
        model = User
        fields = ["username", "role", "is_active"]


class UserEditForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["username", "role", "is_active"]


class ModelForm(forms.ModelForm):
    class Meta:
        model = Model
        fields = ["slug", "enabled", "input_rate", "output_rate"]


class UpstreamForm(forms.ModelForm):
    class Meta:
        model = Upstream
        fields = ["name", "kind", "enabled", "credential_env", "scenario"]

    def clean(self):
        data = super().clean()
        if data.get("kind") == Upstream.Kind.MOCK:
            if data.get("credential_env"):
                self.add_error("credential_env", "模拟上游的凭证环境变量必须留空。")
        elif data.get("kind") == Upstream.Kind.CHATGPT:
            if data.get("credential_env"):
                self.add_error("credential_env", "订阅授权由服务器维护，请将此字段留空。")
            if data.get("scenario") != Upstream.Scenario.SUCCESS:
                self.add_error("scenario", "订阅上游使用默认的成功场景。")
        elif data.get("kind") == Upstream.Kind.OPENAI:
            if not data.get("credential_env") and "credential_env" not in self.errors:
                self.add_error("credential_env", "请输入服务器环境变量名称。")
            if data.get("scenario") != Upstream.Scenario.SUCCESS:
                self.add_error("scenario", "真实上游使用默认的成功场景。")
        return data


class KeyCreationForm(forms.Form):
    user = forms.ModelChoiceField(label="所属用户", queryset=User.objects.order_by("username"))
    name = forms.CharField(label="名称", max_length=100)


class PersonalKeyForm(forms.Form):
    name = forms.CharField(label="名称", max_length=100)


class KeyEditForm(forms.ModelForm):
    class Meta:
        model = ApiKey
        fields = ["name", "status"]

    def clean_status(self):
        status = self.cleaned_data["status"]
        if self.instance.status == ApiKey.Status.REVOKED and status != ApiKey.Status.REVOKED:
            raise forms.ValidationError("撤销后的密钥无法恢复，请签发新密钥。")
        return status


class SearchForm(forms.Form):
    q = forms.CharField(label="搜索", max_length=150, required=False)


class RecordFilter(forms.Form):
    user = forms.ModelChoiceField(label="用户", queryset=User.objects.order_by("username"), required=False)
    model = forms.ModelChoiceField(label="模型", queryset=Model.objects.order_by("slug"), required=False)
    status = forms.ChoiceField(
        label="状态", choices=[("", "全部状态"), *AccessLog.Status.choices], required=False,
    )
    source = forms.ChoiceField(
        label="用量来源", choices=[("", "全部来源"), *Upstream.Kind.choices], required=False,
    )
    start = forms.DateField(label="开始日期", widget=forms.DateInput(attrs={"type": "date"}), required=False)
    end = forms.DateField(label="结束日期", widget=forms.DateInput(attrs={"type": "date"}), required=False)

    def __init__(self, *args, admin, **kwargs):
        super().__init__(*args, **kwargs)
        if not admin:
            self.fields.pop("user")

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["start"] > data["end"]:
            self.add_error("end", "结束日期不能早于开始日期。")
        return data
