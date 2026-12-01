from django.urls import path
from . import views

urlpatterns = [
    path("token", views.CustomTokenObtainPairView.as_view(), name="token_obtain"),
    path("bidding", views.bidding, name="bidding"),
    path("portal_control", views.portal_control, name="portal_control"),
    path("portal_settings", views.portal_settings, name="portal_settings"),
    path("investor_fetch", views.investor_fetch, name="investor_fetch"),
    path("startup_fetch", views.startup_fetch, name="startup_fetch"),
    path("funding_fetch", views.funding_fetch, name="funding_fetch"),
    path("get_own_funding", views.get_own_funding, name="get_own_funding"),
    path(
        "get_investor_profile", views.get_investor_profile, name="get_investor_profile"
    ),
    path(
        "get_startup_investors",
        views.get_startup_investors,
        name="get_startup_investors",
    ),
    path(
        "get_funded_investors",
        views.get_funded_investors,
        name="get_funded_investors",
    ),
    path(
        "get_investor_funded_startups",
        views.get_investor_funded_startups,
        name="get_investor_funded_startups",
    ),
    # Bid History URLs
    path("bid_history/all", views.bid_history_all, name="bid_history_all"),
    path("bid_history/startup/<int:startup_id>", views.bid_history_startup, name="bid_history_startup"),
    path("bid_history/investor", views.bid_history_investor, name="bid_history_investor"),
    path("live_bid_feed", views.live_bid_feed, name="live_bid_feed"),
    path("analytics/startup/<int:startup_id>", views.bid_analytics_startup, name="bid_analytics_startup"),
    path("analytics/investor", views.bid_analytics_investor, name="bid_analytics_investor"),
    path("leaderboard", views.bid_leaderboard, name="bid_leaderboard"),
    path("timeline", views.bid_timeline, name="bid_timeline"),
    path("statistics", views.bid_statistics, name="bid_statistics"),
]