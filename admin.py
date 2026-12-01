from django.contrib import admin
from import_export.admin import (
    ImportExportModelAdmin,
)
from .models import (
    Investor, Startup, Funding, PortalControl,
    BidHistory, BidSession, BidAnalytics, InvestorAnalytics
)


class InvestorAdmin(ImportExportModelAdmin):
    autocomplete_fields = ["user"]
    search_fields = ["name"]


class BidHistoryAdmin(admin.ModelAdmin):
    list_display = ['investor', 'startup', 'action', 'new_amount', 'amount_change', 'timestamp']
    list_filter = ['action', 'timestamp', 'startup__day']
    search_fields = ['investor__name', 'startup__name']
    readonly_fields = ['timestamp', 'amount_change']
    ordering = ['-timestamp']


class BidSessionAdmin(admin.ModelAdmin):
    list_display = ['investor', 'startup', 'initial_bid', 'final_bid', 'total_bid_changes', 'session_start', 'is_active']
    list_filter = ['is_active', 'session_start', 'startup__day']
    search_fields = ['investor__name', 'startup__name']
    readonly_fields = ['session_start', 'duration_seconds']


class BidAnalyticsAdmin(admin.ModelAdmin):
    list_display = ['startup', 'total_unique_bidders', 'total_bid_changes', 'average_bid_amount', 'highest_single_bid']
    readonly_fields = ['last_updated']
    search_fields = ['startup__name']


class InvestorAnalyticsAdmin(admin.ModelAdmin):
    list_display = ['investor', 'total_startups_bid_on', 'total_amount_invested', 'investment_success_rate', 'risk_profile']
    list_filter = ['risk_profile', 'most_active_day']
    readonly_fields = ['last_updated']
    search_fields = ['investor__name']


# Register your models here.
admin.site.register(Investor, InvestorAdmin)
admin.site.register(Startup)
admin.site.register(Funding)
admin.site.register(PortalControl)
admin.site.register(BidHistory, BidHistoryAdmin)
admin.site.register(BidSession, BidSessionAdmin)
admin.site.register(BidAnalytics, BidAnalyticsAdmin)
admin.site.register(InvestorAnalytics, InvestorAnalyticsAdmin)
