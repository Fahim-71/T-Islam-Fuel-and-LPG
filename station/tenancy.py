"""Multi-station support.

Every business record belongs to one Station. The station for the current request is held in a context variable
(set by StationMiddleware, or by the API views). Models that inherit StationOwned get:

- `Model.objects`        -> only the current station's rows (and `.none()` for a user with no station access)
- `Model.all_stations`   -> every row (use deliberately, e.g. for the owner's overview)
- `save()`               -> fills in `station` automatically (from a parent record, else the current station)

Outside a request (management commands, the shell, tests) no station is set, so `objects` is unfiltered and new rows
go to the default station. Wrap code in `use_station(station)` to work on a specific station.
"""
import contextvars
from contextlib import contextmanager

from django.core.exceptions import PermissionDenied
from django.db import models


class _NoAccess:
    def __repr__(self):
        return "NO_ACCESS"


NO_ACCESS = _NoAccess()
_current = contextvars.ContextVar("current_station", default=None)


def current_station():
    return _current.get()


def set_current(station):
    return _current.set(station)


def reset_current(token):
    _current.reset(token)


@contextmanager
def use_station(station):
    token = _current.set(station)
    try:
        yield station
    finally:
        _current.reset(token)


class StationManager(models.Manager):
    def get_queryset(self):
        qs = super().get_queryset()
        station = _current.get()
        if station is None:
            return qs
        if station is NO_ACCESS:
            return qs.none()
        return qs.filter(station=station)


class StationOwned(models.Model):
    # Name of a ForeignKey on this model whose station this record should share (e.g. a Sale follows its product).
    station_from = None

    station = models.ForeignKey("station.Station", on_delete=models.PROTECT, related_name="+", editable=False)

    objects = StationManager()
    all_stations = models.Manager()

    class Meta:
        abstract = True

    def _resolve_station(self):
        if self.station_from:
            parent = getattr(self, self.station_from, None)
            if parent is not None:
                return parent.station
        station = _current.get()
        if station is NO_ACCESS:
            raise PermissionDenied("No station selected.")
        if station is not None:
            return station
        from .models import Station
        return Station.default()

    def save(self, *args, **kwargs):
        if self.station_id is None:
            self.station = self._resolve_station()
        super().save(*args, **kwargs)
