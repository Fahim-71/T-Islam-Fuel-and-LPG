"""Which stations a user may work on, and how the active one is chosen."""
from .models import Station

SESSION_KEY = "station_id"


def accessible_stations(user):
    """Active stations the user may use. Superusers (the owner) can use all of them."""
    if not user.is_authenticated:
        return Station.objects.none()
    qs = Station.objects.filter(is_active=True)
    if user.is_superuser:
        if not qs.exists():
            Station.default()  # a fresh install: make sure the owner has a station to land on
        return qs
    return qs.filter(users=user)


def pick_station(stations, wanted_id=None, wanted_code=None):
    """Choose from a list of stations: by id, else by code, else the oldest."""
    for s in stations:
        if wanted_id is not None and s.pk == wanted_id:
            return s
    for s in stations:
        if wanted_code and s.code == wanted_code:
            return s
    # The default is the oldest station (the "main" one), not whichever sorts first by name.
    return min(stations, key=lambda s: s.pk) if stations else None
