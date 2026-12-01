from django.urls import path

from . import views

urlpatterns = [
    path("", views.Insights.as_view(), name="insights"),
    path("ask/", views.Ask.as_view(), name="ai_ask"),
    path("clear/", views.ClearChat.as_view(), name="ai_clear"),
]
