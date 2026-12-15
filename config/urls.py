from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path
from django.views.generic import RedirectView


def health(request):
    return JsonResponse({"status": "ok", "service": "cybrom-backend"})


urlpatterns = [
    path("", health),
    path("api/health/", health, name="health"),
    path("django-admin/", admin.site.urls),
    path("admin/", RedirectView.as_view(url="/django-admin/")),
    path("api/", include("core.urls")),
]
