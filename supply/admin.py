from django.contrib import admin

from . import models

for model in (models.Bank, models.BankAccount, models.BankTransaction, models.FuelCompany,
              models.CompanyStock, models.SupplyOrder):
    admin.site.register(model)
