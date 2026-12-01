from django.urls import path

from . import views

urlpatterns = [
    path("", views.Overview.as_view(), name="resources"),
    path("equipment/", views.AssetList.as_view(), name="asset_list"),
    path("equipment/new/", views.AssetCreate.as_view(), name="asset_create"),
    path("equipment/<int:pk>/", views.AssetDetail.as_view(), name="asset_detail"),
    path("equipment/<int:pk>/edit/", views.AssetUpdate.as_view(), name="asset_update"),
    path("documents/", views.DocumentList.as_view(), name="document_list"),
    path("documents/new/", views.DocumentCreate.as_view(), name="document_create"),
    path("documents/<int:pk>/edit/", views.DocumentUpdate.as_view(), name="document_update"),
]
