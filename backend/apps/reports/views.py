from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.paginator import Paginator
from django.views import View
from django.views.generic import TemplateView

from apps.accounts.permissions import RoleRequiredMixin

from .forms import ReportFilterForm
from .services import (
    REPORT_DIVISION_SCOPE,
    build_report_context,
    build_report_csv_response,
    build_report_pdf_response,
    get_report_sites_queryset,
)

User = get_user_model()


def _extract_report_filters(params) -> dict:
    return {
        'area_office': params.get('area_office', '').strip(),
        'district': params.get('district', '').strip(),
        'site': params.get('site', '').strip(),
        'provider': params.get('provider', '').strip(),
        'connection_type': params.get('connection_type', '').strip(),
        'date_from': params.get('date_from', '').strip(),
        'date_to': params.get('date_to', '').strip(),
    }


class ReportDashboardView(LoginRequiredMixin, TemplateView):
    """
    Network Reports & Analytics dashboard (/reports/) for EDL Division 03 showing
    inventory, site, provider, connection-type, and Zabbix host/problem summaries.
    """

    template_name = 'reports/dashboard.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        filters = _extract_report_filters(self.request.GET)
        form = ReportFilterForm(initial=filters)
        report_data = build_report_context(filters)

        site_hierarchy_data = [
            {
                'id': str(site.pk),
                'area_office': site.area_office,
                'district': site.district,
                'site_name': site.site_name,
                'label': f'{site.site_name} ({site.district})',
            }
            for site in get_report_sites_queryset().order_by('area_office', 'district', 'site_name')
        ]

        query_no_page = self.request.GET.copy()
        query_no_page.pop('page', None)

        paginator = Paginator(report_data['connections_qs'], 25)
        connections_page_obj = paginator.get_page(self.request.GET.get('page'))

        context.update(report_data)
        context.update(
            {
                'filter_form': form,
                'site_hierarchy_data': site_hierarchy_data,
                'report_division_scope': REPORT_DIVISION_SCOPE,
                'connections_page_obj': connections_page_obj,
                'querystring': query_no_page.urlencode(),
                'can_export': self.request.user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER),
            }
        )
        return context


class ReportPrintView(LoginRequiredMixin, TemplateView):
    """Clean print-optimized view of the filtered network report (/reports/print/)."""

    template_name = 'reports/print.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        filters = _extract_report_filters(self.request.GET)
        context.update(build_report_context(filters))
        return context


class ReportCSVExportView(RoleRequiredMixin, View):
    """Allow Admin and Network Engineer users to export filtered reports as CSV."""

    allowed_roles = (User.Role.ADMIN, User.Role.ENGINEER)

    def get(self, request, *args, **kwargs):
        filters = _extract_report_filters(request.GET)
        report_data = build_report_context(filters)
        return build_report_csv_response(report_data, request.user, request=request)


class ReportPDFExportView(RoleRequiredMixin, View):
    """Allow Admin and Network Engineer users to export filtered reports as PDF."""

    allowed_roles = (User.Role.ADMIN, User.Role.ENGINEER)

    def get(self, request, *args, **kwargs):
        filters = _extract_report_filters(request.GET)
        report_data = build_report_context(filters)
        return build_report_pdf_response(report_data, request.user, request=request)
