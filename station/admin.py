from django.contrib import admin

from . import models

for model in (models.Product, models.Tank, models.Pump, models.Customer, models.Supplier, models.Sale,
              models.Purchase, models.StockAdjustment, models.CustomerPayment, models.Expense, models.PriceChange):
    admin.site.register(model)
