from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("supply/", include("supply.urls")),
    path("hr/", include("hr.urls")),
    path("assets/", include("assets.urls")),
    path("ai/", include("insights.urls")),
    path("sms/", include("notify.urls")),
    path("api/v1/", include("api.urls")),
    path("", include("station.urls")),
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
