from django.db import transaction

from station.models import Expense

from .models import MaintenanceLog


@transaction.atomic
def log_maintenance(asset, user, record_expense=True, **fields):
    """Save a maintenance entry, move the asset's last-service date forward, and optionally book the cost as an expense."""
    log = MaintenanceLog.objects.create(asset=asset, created_by=user, **fields)
    if log.kind != MaintenanceLog.Kind.REPAIR and (asset.last_service is None or log.date >= asset.last_service):
        asset.last_service = log.date
        asset.save(update_fields=["last_service"])
    if log.kind == MaintenanceLog.Kind.REPAIR and asset.status == asset.Status.NEEDS_REPAIR:
        asset.status = asset.Status.WORKING
        asset.save(update_fields=["status"])
    if record_expense and log.cost > 0:
        log.expense = Expense.objects.create(
            date=log.date, category=Expense.Category.MAINTENANCE, amount=log.cost, created_by=user,
            note=f"{asset.name}: {log.description}"[:200])
        log.save(update_fields=["expense"])
    return log


def attention_items():
    """Things that need action soon: overdue / due-soon services, broken equipment, expired / expiring documents."""
    from django.urls import reverse

    from .models import Asset, Document

    items = []
    for a in Asset.objects.filter(is_active=True):
        url = reverse("asset_detail", args=[a.pk])
        if a.status != Asset.Status.WORKING:
            items.append(("danger", f"{a.name} - {a.get_status_display().lower()}", url))
        elif a.service_state == "overdue":
            items.append(("danger", f"{a.name} - service overdue since {a.next_service:%d %b %Y}", url))
        elif a.service_state == "soon":
            items.append(("warning", f"{a.name} - service due {a.next_service:%d %b %Y}", url))
    for d in Document.objects.exclude(expiry_date=None):
        url = reverse("document_update", args=[d.pk])
        if d.state == "expired":
            items.append(("danger", f"{d.title} - expired {d.expiry_date:%d %b %Y}", url))
        elif d.state == "soon":
            items.append(("warning", f"{d.title} - expires in {d.days_left} day(s)", url))
    items.sort(key=lambda i: i[0] != "danger")
    return items
