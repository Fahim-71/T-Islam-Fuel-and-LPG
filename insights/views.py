import json

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from station.permissions import ManagerRequiredMixin

from . import analytics, assistant

MAX_QUESTION = 500
HOURLY_LIMIT = 30  # questions per user per hour; each one costs API money
HISTORY_TURNS = 6


class Insights(ManagerRequiredMixin, TemplateView):
    template_name = "insights/insights.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        forecast = analytics.sales_forecast()
        peak = max((v for _, v in forecast), default=0) or 1
        ctx.update(
            insights=analytics.insights(), stock=analytics.stock_forecast(),
            forecast=[(d, v, int(v / peak * 100)) for d, v in forecast],
            forecast_total=sum((v for _, v in forecast), 0),
            ai_enabled=bool(settings.ANTHROPIC_API_KEY), ai_model=settings.AI_MODEL,
            examples=["How much did we sell today compared with yesterday?", "Which tank will run out first and what should I order?",
                      "Who owes us the most money?", "Which company is cheapest for 10,000 litres of diesel?",
                      "What needs my attention this week?"],
        )
        return ctx


class Ask(ManagerRequiredMixin, View):
    http_method_names = ["post"]

    def post(self, request):
        try:
            question = (json.loads(request.body or b"{}").get("question") or "").strip()
        except (ValueError, AttributeError):
            return JsonResponse({"error": "Bad request."}, status=400)
        if not question:
            return JsonResponse({"error": "Type a question first."}, status=400)
        if len(question) > MAX_QUESTION:
            return JsonResponse({"error": f"Please keep the question under {MAX_QUESTION} characters."}, status=400)

        key = f"ai-rate:{request.user.pk}:{timezone.now():%Y%m%d%H}"
        used = cache.get(key, 0)
        if used >= HOURLY_LIMIT:
            return JsonResponse({"error": "Question limit for this hour reached. Try again later."}, status=429)

        history = request.session.get("ai_history", [])[-HISTORY_TURNS * 2:]
        try:
            answer = assistant.ask(question, history)
        except assistant.AssistantUnavailable as e:
            return JsonResponse({"error": str(e)}, status=503)
        cache.set(key, used + 1, 3600)
        # Keep only the plain Q&A text (not the large data snapshot) for follow-up questions.
        history = history + [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
        request.session["ai_history"] = history[-HISTORY_TURNS * 2:]
        return JsonResponse({"answer": answer})


class ClearChat(ManagerRequiredMixin, View):
    http_method_names = ["post"]

    def post(self, request):
        request.session.pop("ai_history", None)
        return JsonResponse({"ok": True})
