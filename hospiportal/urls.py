from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    health_check,
    team_lead_login,
    team_lead_google_oauth,
    team_lead_me,
    get_my_team,
    search_accommodation_team,
    arriving_details_view,
    TeamLeadViewSet,
    ArrivingDetailsViewSet,
    # NOTE: team_lead_register intentionally removed — public self-registration
    # allowed anyone to create an account (and pick their own role, e.g. Admin).
    # Team Leads come from summit26 data; Admins/Coordies are created in Django admin.
    hostels_list_view,
    create_room_view,
    toggle_room_status_view,
    room_detail_view,
    delete_room_view,
    room_allotments_view,
    run_auto_allotment_view,
    manual_assign_room_view,
    scan_queue_qr_view,
    get_my_queue_token_view,
    get_hospi_desk_qr_view,
    coordie_queue_view,
    coordie_mark_present_view,
    coordie_mark_absent_view,
    get_serving_tokens_view,
    update_serving_token_view,
)

router = DefaultRouter()
router.register(r"leads", TeamLeadViewSet, basename="team-lead")
router.register(r"arriving-records", ArrivingDetailsViewSet, basename="arriving-records")

urlpatterns = [
    path("health/", health_check, name="health-check"),
    path("login/", team_lead_login, name="team-lead-login"),
    path("admin_login/", team_lead_login, name="team-lead-admin-login"),
    path("login/google-oauth/", team_lead_google_oauth, name="team-lead-google-oauth"),
    path("me/", team_lead_me, name="team-lead-me"),
    path("my-team/", get_my_team, name="team-lead-my-team"),
    path("search-team/", search_accommodation_team, name="search-accommodation-team"),
    path("arriving-details/", arriving_details_view, name="arriving-details"),
    # Hostel and Room Status endpoints
    path("hostels/", hostels_list_view, name="hostels-list-create"),
    path("rooms/", create_room_view, name="rooms-create"),
    path("rooms/<int:room_id>/toggle-status/", toggle_room_status_view, name="room-toggle-status"),
    path("rooms/<int:room_id>/", room_detail_view, name="room-detail"),
    # Room Allotments
    path("room-allotments/", room_allotments_view, name="room-allotments"),
    path("room-allotments/auto-allot/", run_auto_allotment_view, name="room-auto-allot"),
    path("room-allotments/manual-assign/", manual_assign_room_view, name="room-manual-assign"),
    # Hospitality Desk Queue & Token Allotment
    path("queue/scan/", scan_queue_qr_view, name="queue-scan-qr"),
    path("queue/my-token/", get_my_queue_token_view, name="queue-my-token"),
    path("queue/qr-payload/", get_hospi_desk_qr_view, name="queue-qr-payload"),
    # Coordie & Admin Desk Management
    path("coordie/queue/", coordie_queue_view, name="coordie-queue"),
    path("coordie/mark-present/", coordie_mark_present_view, name="coordie-mark-present"),
    path("coordie/mark-absent/", coordie_mark_absent_view, name="coordie-mark-absent"),
    # Live Token Screen
    path("queue/serving-tokens/", get_serving_tokens_view, name="queue-serving-tokens"),
    path("queue/update-serving-token/", update_serving_token_view, name="queue-update-serving-token"),
    path("", include(router.urls)),
]
