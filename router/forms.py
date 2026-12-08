from django import forms
from django.contrib.auth.forms import BaseUserCreationForm
from django.utils.translation import gettext_lazy as _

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
                self.add_error("credential_env", _("Leave the credential variable blank for a mock upstream."))
        elif data.get("kind") == Upstream.Kind.CHATGPT:
            if data.get("credential_env"):
                self.add_error("credential_env", _("Leave this field blank. The server manages subscription authorization."))
            if data.get("scenario") != Upstream.Scenario.SUCCESS:
                self.add_error("scenario", _("Select the default success scenario for a subscription upstream."))
        elif data.get("kind") == Upstream.Kind.OPENAI:
            if not data.get("credential_env") and "credential_env" not in self.errors:
                self.add_error("credential_env", _("Enter the name of the server environment variable."))
            if data.get("scenario") != Upstream.Scenario.SUCCESS:
                self.add_error("scenario", _("Select the default success scenario for an OpenAI upstream."))
        return data


class KeyCreationForm(forms.Form):
    user = forms.ModelChoiceField(label=_("Owner"), queryset=User.objects.order_by("username"))
    name = forms.CharField(label=_("Name"), max_length=100)


class PersonalKeyForm(forms.Form):
    name = forms.CharField(label=_("Name"), max_length=100)


class KeyEditForm(forms.ModelForm):
    class Meta:
        model = ApiKey
        fields = ["name", "status"]

    def clean_status(self):
        status = self.cleaned_data["status"]
        if self.instance.status == ApiKey.Status.REVOKED and status != ApiKey.Status.REVOKED:
            raise forms.ValidationError(_("This key has been revoked. Issue a new key to restore access."))
        return status


class SearchForm(forms.Form):
    q = forms.CharField(label=_("Search"), max_length=150, required=False)


class RecordFilter(forms.Form):
    user = forms.ModelChoiceField(label=_("User"), queryset=User.objects.order_by("username"), required=False)
    model = forms.ModelChoiceField(label=_("Model"), queryset=Model.objects.order_by("slug"), required=False)
    status = forms.ChoiceField(
        label=_("Status"), choices=[("", _("All statuses")), *AccessLog.Status.choices], required=False,
    )
    source = forms.ChoiceField(
        label=_("Usage source"), choices=[("", _("All sources")), *Upstream.Kind.choices], required=False,
    )
    start = forms.DateField(label=_("Start date"), widget=forms.DateInput(attrs={"type": "date"}), required=False)
    end = forms.DateField(label=_("End date"), widget=forms.DateInput(attrs={"type": "date"}), required=False)

    def __init__(self, *args, admin, **kwargs):
        super().__init__(*args, **kwargs)
        if not admin:
            self.fields.pop("user")

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["start"] > data["end"]:
            self.add_error("end", _("End date must be on or after the start date."))
        return data
