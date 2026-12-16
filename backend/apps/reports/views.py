from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.paginator import Paginator
from django.views import View
from django.views.generic import TemplateView

from apps.accounts.permissions import RoleRequiredMixin

from .forms import DeviceConnectivityReportFilterForm
from .services import (
    build_device_connectivity_csv_response,
    build_device_connectivity_pdf_response,
    build_device_connectivity_report,
)

User = get_user_model()


def _extract_report_filters(params) -> dict:
    raw_scope = (params.get('location_scope') or '').strip().upper()
    area_office = params.get('area_office', '').strip()
    district = params.get('district', '').strip()
    site = params.get('site', '').strip()

    if not raw_scope:
        if site:
            raw_scope = 'SITE'
        elif district:
            raw_scope = 'DISTRICT'
        elif area_office:
            raw_scope = 'AREA_OFFICE'
        else:
            raw_scope = 'ALL'

    return {
        'location_scope': raw_scope,
        'area_office': area_office,
        'district': district,
        'site': site,
        'device_type': params.get('device_type', '').strip().upper(),
        'connectivity': params.get('connectivity', '').strip().upper(),
    }


class DeviceConnectivityReportView(LoginRequiredMixin, TemplateView):
    """
    Main Reports page (/reports/) displaying the unified All Registered Devices
    Connectivity Report (Routers, Switches, PCs, and Other registered devices).
    """

    template_name = 'reports/dashboard.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        filters = _extract_report_filters(self.request.GET)
        form = DeviceConnectivityReportFilterForm(initial=filters)
        report_data = build_device_connectivity_report(filters)

        query_no_page = self.request.GET.copy()
        query_no_page.pop('page', None)

        paginator = Paginator(report_data['devices'], 25)
        devices_page_obj = paginator.get_page(self.request.GET.get('page'))

        context.update(report_data)
        context.update(
            {
                'filter_form': form,
                'devices_page_obj': devices_page_obj,
                'querystring': query_no_page.urlencode(),
                'can_export': self.request.user.has_any_role(User.Role.ADMIN, User.Role.ENGINEER),
            }
        )
        return context


class DeviceConnectivityPrintView(LoginRequiredMixin, TemplateView):
    """Print-optimized view of the filtered All Registered Devices Connectivity Report (/reports/print/)."""

    template_name = 'reports/print.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        filters = _extract_report_filters(self.request.GET)
        context.update(build_device_connectivity_report(filters))
        return context


class DeviceConnectivityCSVExportView(RoleRequiredMixin, View):
    """Allow Admin and Network Engineer users to export the Device Connectivity Report as CSV."""

    allowed_roles = (User.Role.ADMIN, User.Role.ENGINEER)

    def get(self, request, *args, **kwargs):
        filters = _extract_report_filters(request.GET)
        report_data = build_device_connectivity_report(filters)
        return build_device_connectivity_csv_response(report_data, request.user, request=request)


class DeviceConnectivityPDFExportView(RoleRequiredMixin, View):
    """Allow Admin and Network Engineer users to export the Device Connectivity Report as PDF."""

    allowed_roles = (User.Role.ADMIN, User.Role.ENGINEER)

    def get(self, request, *args, **kwargs):
        filters = _extract_report_filters(request.GET)
        report_data = build_device_connectivity_report(filters)
        return build_device_connectivity_pdf_response(report_data, request.user, request=request)
