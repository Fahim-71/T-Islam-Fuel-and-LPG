from django.contrib import messages
from django.db.models import Count
from django.shortcuts import redirect
from django.urls import reverse, reverse_lazy
from django.views.generic import CreateView, DetailView, ListView, TemplateView, UpdateView

from station.permissions import ManagerRequiredMixin

from . import forms, services
from .models import Asset, Document


class Overview(ManagerRequiredMixin, TemplateView):
    """One page for every resource: counts per category and everything that needs attention."""
    template_name = "assets/overview.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        counts = {r["category"]: r for r in Asset.objects.filter(is_active=True).values("category").annotate(n=Count("id"))}
        labels = dict(Asset.Category.choices)
        ctx["categories"] = [(c, labels[c], counts.get(c, {}).get("n", 0)) for c in labels]
        ctx["attention"] = services.attention_items()
        ctx["documents"] = Document.objects.exclude(expiry_date=None)[:6]
        ctx["asset_total"] = sum(v["n"] for v in counts.values())
        return ctx


class AssetList(ManagerRequiredMixin, ListView):
    template_name = "assets/asset_list.html"

    def get_queryset(self):
        qs = Asset.objects.all()
        if self.request.GET.get("category"):
            qs = qs.filter(category=self.request.GET["category"])
        if not self.request.GET.get("all"):
            qs = qs.filter(is_active=True)
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["categories"] = Asset.Category.choices
        ctx["current"] = self.request.GET.get("category", "")
        return ctx


class AssetCreate(ManagerRequiredMixin, CreateView):
    template_name = "station/form.html"
    form_class = forms.AssetForm
    success_url = reverse_lazy("asset_list")
    extra_context = {"title": "Add equipment", "cancel_url": reverse_lazy("asset_list")}


class AssetUpdate(ManagerRequiredMixin, UpdateView):
    template_name = "station/form.html"
    form_class = forms.AssetForm
    model = Asset
    extra_context = {"title": "Edit equipment"}

    def get_success_url(self):
        return reverse("asset_detail", args=[self.object.pk])


class AssetDetail(ManagerRequiredMixin, DetailView):
    template_name = "assets/asset_detail.html"
    model = Asset

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["form"] = kwargs.get("form") or forms.MaintenanceForm()
        ctx["logs"] = self.object.logs.all()[:25]
        ctx["documents"] = self.object.documents.all()
        return ctx

    def post(self, request, pk):
        self.object = self.get_object()
        form = forms.MaintenanceForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            services.log_maintenance(self.object, request.user, record_expense=data.pop("record_expense"), **data)
            messages.success(request, "Maintenance recorded.")
            return redirect("asset_detail", pk=pk)
        return self.render_to_response(self.get_context_data(form=form))


class DocumentList(ManagerRequiredMixin, ListView):
    template_name = "assets/document_list.html"

    def get_queryset(self):
        qs = Document.objects.select_related("asset", "employee")
        if self.request.GET.get("category"):
            qs = qs.filter(category=self.request.GET["category"])
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["categories"] = Document.Category.choices
        ctx["current"] = self.request.GET.get("category", "")
        return ctx


class DocumentCreate(ManagerRequiredMixin, CreateView):
    template_name = "station/form.html"
    form_class = forms.DocumentForm
    success_url = reverse_lazy("document_list")
    extra_context = {"title": "Add document", "cancel_url": reverse_lazy("document_list")}

    def get_initial(self):
        return {k: self.request.GET[k] for k in ("asset", "employee", "category") if self.request.GET.get(k)}


class DocumentUpdate(ManagerRequiredMixin, UpdateView):
    template_name = "station/form.html"
    form_class = forms.DocumentForm
    model = Document
    success_url = reverse_lazy("document_list")
    extra_context = {"title": "Edit document", "cancel_url": reverse_lazy("document_list")}
