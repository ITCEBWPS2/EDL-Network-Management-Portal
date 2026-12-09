from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import DatabaseError, connection
from django.http import JsonResponse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.generic import TemplateView
from pymongo.errors import PyMongoError


@method_decorator(never_cache, name='dispatch')
class HealthCheckView(View):
    """Lightweight unauthenticated readiness probe for reverse proxies and tunnels."""

    http_method_names = ['get', 'head', 'options']

    def get(self, request, *args, **kwargs):
        try:
            if connection.vendor == 'mongodb':
                connection.ensure_connection()
                connection.database.command('ping')
            else:
                with connection.cursor() as cursor:
                    cursor.execute('SELECT 1')
                    cursor.fetchone()
        except (DatabaseError, PyMongoError):
            return JsonResponse({'status': 'error', 'database': 'unavailable'}, status=503)
        return JsonResponse({'status': 'ok', 'database': 'ok'}, status=200)


class HomeMenuView(LoginRequiredMixin, TemplateView):
    """
    Main menu portal landing page with Search, Monitor, and Reports feature cards.
    """

    template_name = 'core/home.html'


class ModulePlaceholderView(LoginRequiredMixin, TemplateView):
    """
    Placeholder route for upcoming portal modules (Search, Monitor, Reports)
    so Main Menu navigation remains functional during Phase 1 setup.
    """

    template_name = 'core/module_placeholder.html'
    module_title = ''
    module_summary = ''
    module_phase = ''

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['module_title'] = self.module_title
        context['module_summary'] = self.module_summary
        context['module_phase'] = self.module_phase
        return context
