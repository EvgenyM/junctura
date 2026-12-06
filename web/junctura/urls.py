from django.contrib import admin
from django.urls import include, path
from core.api import api
from core.views import view_summary

# /metrics is unauthenticated on purpose so Prometheus can scrape it from
# inside the Docker network. That is safe only as long as the junctura-web
# port is not exposed beyond the host.
# FIXME(prod): before publishing the service to an untrusted network, either
# (a) bind gunicorn to an internal interface and front it with a reverse
# proxy that strips /metrics from the public route, or (b) require auth on
# /metrics (django-prometheus-metrics middleware pattern, or an
# IP-allowlist decorator on the include'd view).
urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", api.urls),
    path("content/<str:content_id>/summary/", view_summary, name="summary_view"),
    path("", include("django_prometheus.urls")),
]
