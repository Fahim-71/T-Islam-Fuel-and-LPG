from django.shortcuts import render

from .access import SESSION_KEY, accessible_stations, pick_station
from .tenancy import NO_ACCESS, reset_current, set_current

# The API picks its station itself (token logins happen after middleware); static files and the login need none.
SKIP_PREFIXES = ("/api/", "/static/", "/media/")
ALLOWED_WITHOUT_STATION = ("/login/", "/logout/", "/password/", "/django-admin/")


class StationMiddleware:
    """Sets the active station for the request. Every station-owned query is then limited to it."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.station = None
        request.accessible_stations = []
        token = None
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and not request.path.startswith(SKIP_PREFIXES):
            stations = list(accessible_stations(user))
            chosen = pick_station(stations, wanted_id=request.session.get(SESSION_KEY))
            request.accessible_stations = stations
            request.station = chosen
            if chosen is not None:
                request.session[SESSION_KEY] = chosen.pk
                token = set_current(chosen)
            else:
                # A signed-in person with no station: they can see nothing, and are told why.
                token = set_current(NO_ACCESS)
                if not request.path.startswith(ALLOWED_WITHOUT_STATION):
                    try:
                        return render(request, "station/no_station.html", status=403)
                    finally:
                        reset_current(token)
        try:
            return self.get_response(request)
        finally:
            if token is not None:
                reset_current(token)
