from urllib.parse import quote_plus

from django.conf import settings

from .permissions import is_manager


def roles(request):
    query = settings.STATION_MAP_QUERY.strip()
    link = settings.STATION_MAP_LINK.strip()
    if not link and query:
        link = f"https://www.google.com/maps/search/?api=1&query={quote_plus(query)}"
    return {
        "is_manager": is_manager(request.user),
        "currency": settings.CURRENCY_SYMBOL,
        "station_name": settings.STATION_NAME,
        "station_address": settings.STATION_ADDRESS,
        "station_phone": settings.STATION_PHONE,
        # Embeddable map (no API key needed) and the link that opens Google Maps.
        "map_embed": f"https://maps.google.com/maps?q={quote_plus(query)}&z=16&output=embed" if query else "",
        "map_link": link if link.startswith("https://") else "",
    }
