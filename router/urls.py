from django.contrib.auth.views import LogoutView
from django.urls import path

from . import gateway, views

urlpatterns = [
    path("", views.home, name="home"),
    path("login/", views.SignIn.as_view(), name="login"),
    path("register/", views.register, name="register"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("console/reports/", views.reports, name="reports"),
    path("console/usage/users/", views.usage_report, {"theme": "users"}, name="usage-users"),
    path("console/usage/models/", views.usage_report, {"theme": "models"}, name="usage-models"),
    path("console/<slug:section>/", views.entity_list, name="entity"),
    path("console/<slug:section>/<int:pk>/", views.detail, name="detail"),
    path("v1/responses", gateway.responses, name="responses"),
    path("v1/responses/", gateway.responses),
    path("v1/models", gateway.upstream_models, name="upstream-models"),
    path("v1/models/", gateway.upstream_models),
]
