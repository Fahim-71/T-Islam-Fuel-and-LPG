"""Every pump and tank automatically gets an equipment record so its service history and documents have a home."""
from django.db.models.signals import post_save
from django.dispatch import receiver

from station.models import Pump, Tank

from .models import Asset


@receiver(post_save, sender=Pump)
def pump_asset(sender, instance, created, **kwargs):
    asset, _ = Asset.all_stations.get_or_create(
        pump=instance, defaults={"station": instance.station, "name": instance.name, "category": Asset.Category.DISPENSER,
                                 "location": "Forecourt", "rating": f"Dispenses {instance.tank.product}"})
    if not created and asset.name != instance.name:
        Asset.all_stations.filter(pk=asset.pk).update(name=instance.name)


@receiver(post_save, sender=Tank)
def tank_asset(sender, instance, created, **kwargs):
    asset, _ = Asset.all_stations.get_or_create(
        tank=instance, defaults={"station": instance.station, "name": instance.name, "category": Asset.Category.TANK,
                                 "location": "Underground", "rating": f"{instance.capacity:,.0f} L {instance.product}"})
    if not created and asset.name != instance.name:
        Asset.all_stations.filter(pk=asset.pk).update(name=instance.name)
