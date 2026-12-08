from django.urls import include, path

from router.views import console_language

urlpatterns = [
    path("i18n/setlang/", console_language, name="set_language"),
    path("", include("router.urls")),
]
