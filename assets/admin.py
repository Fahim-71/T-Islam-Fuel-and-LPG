from django.contrib import admin

from . import models

for model in (models.Asset, models.MaintenanceLog, models.Document):
    admin.site.register(model)
