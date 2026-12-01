from types import SimpleNamespace
from urllib.parse import quote_plus

from django.conf import settings

from .models import Station
from .permissions import is_manager


def _display_station(request):
    """The station to show in headers: the user's active one, else the first in the database, else the settings."""
    station = getattr(request, "station", None)
    if station is not None:
        return station
    station = Station.objects.filter(is_active=True).order_by("id").first()
    if station is not None:
        return station
    return SimpleNamespace(name=settings.STATION_NAME, address=settings.STATION_ADDRESS, phone=settings.STATION_PHONE,
                           map_query=settings.STATION_MAP_QUERY, map_link=settings.STATION_MAP_LINK,
                           bin_number=settings.STATION_BIN, code="main", pk=None)


def roles(request):
    station = _display_station(request)
    query = (station.map_query or "").strip()
    link = (station.map_link or "").strip()
    if not link and query:
        link = f"https://www.google.com/maps/search/?api=1&query={quote_plus(query)}"
    switchable = getattr(request, "accessible_stations", [])
    return {
        "is_manager": is_manager(request.user),
        "currency": settings.CURRENCY_SYMBOL,
        "station": station,
        "station_name": station.name,
        "station_address": station.address,
        "station_phone": station.phone,
        # Embeddable map (no API key needed) and the link that opens Google Maps.
        "map_embed": f"https://maps.google.com/maps?q={quote_plus(query)}&z=16&output=embed" if query else "",
        "map_link": link if link.startswith("https://") else "",
        "switchable_stations": switchable if len(switchable) > 1 else [],
        "multi_station": len(switchable) > 1 or bool(getattr(request.user, "is_superuser", False)),
    }
