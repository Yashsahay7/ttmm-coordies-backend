import logging
from rest_framework import status, viewsets
from rest_framework.decorators import api_view, permission_classes, authentication_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from django.conf import settings

from .models import (
    TeamLead,
    ArrivingDetails,
    ArrivingTeamMember,
    Hostel,
    Room,
    RoomAllotment,
    RoomAllotmentMember,
    HospiQueueToken,
    HospiQueueCounter,
)
from .serializers import (
    TeamLeadSerializer,
    TeamLeadLoginSerializer,
    ArrivingDetailsSerializer,
    HostelSerializer,
    RoomSerializer,
    RoomAllotmentSerializer,
)
from .authentication import (
    create_jwt_token,
    TeamLeadJWTAuthentication,
    IsTeamLead,
    IsTeamLeadOrReadOnly,
    IsCoordieOrAdmin,
    IsAdmin,
)

logger = logging.getLogger(__name__)


def get_team_lead_accommodation_data(email):
    """
    Searches summit26.models.AccomodationTeam for team_lead_email matching the given email.
    Returns list of formatted team data dictionaries, or None if no team found.
    """
    clean_email = (email or "").lower().strip()
    if not clean_email:
        return None

    try:
        from summit26.models import AccomodationTeam

        teams = AccomodationTeam.objects.filter(
            team_lead_email__iexact=clean_email
        ).prefetch_related("members")

        if not teams.exists():
            return None

        results = []
        for team in teams:
            members = [
                {
                    "id": m.id,
                    "name": m.name,
                    "email": m.email,
                    "gender": m.gender,
                    "contact": m.contact,
                    "esummit_id": m.esummit_id or "",
                }
                for m in team.members.all()
            ]
            results.append(
                {
                    "id": team.id,
                    "team_name": team.team_name,
                    "team_lead_name": team.team_lead_name,
                    "team_lead_email": team.team_lead_email,
                    "total_males": team.total_males,
                    "total_females": team.total_females,
                    "total_members": team.total_members,
                    "members": members,
                }
            )
        return results
    except Exception as e:
        logger.error(f"Error fetching AccomodationTeam for {clean_email}: {e}")
        return None


@api_view(["GET"])
@permission_classes([AllowAny])
def health_check(request):
    return Response(
        {"status": "ok", "app": "hospiportal", "auth": "TeamLead only"},
        status=status.HTTP_200_OK,
    )




@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def team_lead_login(request):
    """
    Authenticate Team Lead via email and password.
    Queries summit26.models.AccomodationTeam to retrieve team lead and team members info.
    """
    serializer = TeamLeadLoginSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(
            {"success": False, "errors": serializer.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )

    email = serializer.validated_data["email"].lower().strip()
    password = serializer.validated_data["password"]

    # Search in summit26 Accommodation Team
    team_data = get_team_lead_accommodation_data(email)

    team_lead = TeamLead.objects.filter(email=email).first()

    # If TeamLead does not exist yet but exists in summit26 AccomodationTeam, initialize TeamLead account
    if not team_lead and team_data:
        lead_name = team_data[0].get("team_lead_name", "")
        team_lead = TeamLead.objects.create(
            email=email,
            name=lead_name,
            contact="",
            is_active=True,
        )
        team_lead.set_password(password)
        team_lead.save()
    elif not team_lead and not team_data:
        return Response(
            {
                "success": False,
                "message": "Access restricted: No authorized Team Lead account or Accommodation Team found for this email in Summit 26.",
                "teams": [],
                "has_team": False,
            },
            status=status.HTTP_401_UNAUTHORIZED,
        )

    # Check active status
    if not team_lead.is_active:
        return Response(
            {
                "success": False,
                "message": "Your Team Lead account is currently inactive. Please contact the administrator.",
            },
            status=status.HTTP_403_FORBIDDEN,
        )

    # Verify password
    if not team_lead.check_password(password):
        return Response(
            {
                "success": False,
                "message": "Invalid password. Please check your credentials.",
            },
            status=status.HTTP_401_UNAUTHORIZED,
        )

    # Generate JWT Token for Team Lead
    token = create_jwt_token(
        {
            "user_id": team_lead.id,
            "email": team_lead.email,
            "name": team_lead.name,
            "role": team_lead.role,
            "user_type": "team_lead",
        }
    )

    has_filled = team_lead.filled_the_mandatory_form or ArrivingDetails.objects.filter(
        team_lead_email__iexact=team_lead.email
    ).exists()
    if has_filled and not team_lead.filled_the_mandatory_form:
        TeamLead.objects.filter(pk=team_lead.pk).update(filled_the_mandatory_form=True)
        team_lead.filled_the_mandatory_form = True

    user_data = {
        "id": team_lead.id,
        "email": team_lead.email,
        "name": team_lead.name or team_lead.email.split("@")[0],
        "phone": team_lead.contact,
        "filled_the_mandatory_form": team_lead.filled_the_mandatory_form,
        "role": team_lead.role,
        "user_type": "team_lead",
    }

    return Response(
        {
            "success": True,
            "message": "Login successful. Welcome to Hospitality Portal!",
            "token": token,
            "access": token,
            "user": user_data,
            "team_lead": user_data,
            "teams": team_data or [],
            "has_team": bool(team_data),
        },
        status=status.HTTP_200_OK,
    )




@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def team_lead_google_oauth(request):
    """
    Authenticate Team Lead using Google OAuth ID token.
    Searches summit26 AccomodationTeam for the Google account's email.
    """
    id_token_str = request.data.get("id_token")
    if not id_token_str:
        return Response(
            {"success": False, "message": "Google id_token is required."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    email = None
    try:
        from google.oauth2 import id_token as google_id_token
        from google.auth.transport import requests as google_requests

        client_id = getattr(
            settings,
            "GOOGLE_CLIENT_ID",
            "328235204991-7n8jkmsji80gfs22v2qs8nlh0dult6r7.apps.googleusercontent.com",
        )
        id_info = google_id_token.verify_oauth2_token(
            id_token_str, google_requests.Request(), client_id, clock_skew_in_seconds=10
        )
        email = id_info.get("email")
    except Exception as e:
        logger.warning(f"Google verify_oauth2_token failed, fallback to payload decode: {e}")
        try:
            import jwt

            unverified = jwt.decode(id_token_str, options={"verify_signature": False})
            email = unverified.get("email")
        except Exception as inner_e:
            logger.error(f"Failed to parse Google id_token: {inner_e}")
            return Response(
                {"success": False, "message": "Failed to verify Google credentials."},
                status=status.HTTP_400_BAD_REQUEST,
            )

    if not email:
        return Response(
            {"success": False, "message": "No email found in Google token."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    email = email.lower().strip()
    team_data = get_team_lead_accommodation_data(email)

    team_lead = TeamLead.objects.filter(email=email).first()
    if not team_lead and team_data:
        lead_name = team_data[0].get("team_lead_name", "")
        team_lead = TeamLead.objects.create(
            email=email,
            name=lead_name,
            contact="",
            is_active=True,
        )
    elif not team_lead and not team_data:
        return Response(
            {
                "success": False,
                "message": f"Access restricted: {email} is not registered as an authorized Team Lead or Accommodation Team in Summit 26.",
            },
            status=status.HTTP_403_FORBIDDEN,
        )

    if not team_lead.is_active:
        return Response(
            {
                "success": False,
                "message": "Your Team Lead account is inactive. Please contact the administrator.",
            },
            status=status.HTTP_403_FORBIDDEN,
        )

    token = create_jwt_token(
        {
            "user_id": team_lead.id,
            "email": team_lead.email,
            "name": team_lead.name,
            "role": team_lead.role,
            "user_type": "team_lead",
        }
    )

    has_filled = team_lead.filled_the_mandatory_form or ArrivingDetails.objects.filter(
        team_lead_email__iexact=team_lead.email
    ).exists()
    if has_filled and not team_lead.filled_the_mandatory_form:
        TeamLead.objects.filter(pk=team_lead.pk).update(filled_the_mandatory_form=True)
        team_lead.filled_the_mandatory_form = True

    user_data = {
        "id": team_lead.id,
        "email": team_lead.email,
        "name": team_lead.name or team_lead.email.split("@")[0],
        "phone": team_lead.contact,
        "filled_the_mandatory_form": team_lead.filled_the_mandatory_form,
        "role": team_lead.role,
        "user_type": "team_lead",
    }

    return Response(
        {
            "success": True,
            "message": "Signed in successfully with Google.",
            "token": token,
            "access": token,
            "user": user_data,
            "team_lead": user_data,
            "teams": team_data or [],
            "has_team": bool(team_data),
        },
        status=status.HTTP_200_OK,
    )




@api_view(["GET"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([IsTeamLead])
def get_my_team(request):
    """
    Returns accommodation team details and all members for the authenticated Team Lead.
    If no team is found for this email, returns 'No data found'.
    """
    email = request.user.email
    team_data = get_team_lead_accommodation_data(email)

    if not team_data:
        return Response(
            {
                "success": False,
                "message": "No data found",
                "teams": [],
                "has_team": False,
            },
            status=status.HTTP_200_OK,
        )

    return Response(
        {
            "success": True,
            "teams": team_data,
            "has_team": True,
        },
        status=status.HTTP_200_OK,
    )




@api_view(["GET"])
@permission_classes([AllowAny])
def search_accommodation_team(request):
    """
    Search Accommodation Team in Summit 26 by team lead email.
    If email not found in AccomodationTeam, returns 'No data found'.
    """
    email = request.query_params.get("email", "").strip()
    if not email:
        return Response(
            {"success": False, "message": "Email parameter is required."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    team_data = get_team_lead_accommodation_data(email)
    if not team_data:
        return Response(
            {
                "success": False,
                "message": "No data found",
                "teams": [],
                "has_team": False,
            },
            status=status.HTTP_200_OK,
        )

    return Response(
        {
            "success": True,
            "teams": team_data,
            "has_team": True,
        },
        status=status.HTTP_200_OK,
    )




@api_view(["GET"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([IsTeamLead])
def team_lead_me(request):
    """
    Get current logged in Team Lead profile along with their accommodation team data.
    """
    team_lead = request.user
    team_data = get_team_lead_accommodation_data(team_lead.email)

    has_filled = team_lead.filled_the_mandatory_form or ArrivingDetails.objects.filter(
        team_lead_email__iexact=team_lead.email
    ).exists()
    if has_filled and not team_lead.filled_the_mandatory_form:
        TeamLead.objects.filter(pk=team_lead.pk).update(filled_the_mandatory_form=True)
        team_lead.filled_the_mandatory_form = True

    return Response(
        {
            "success": True,
            "user": {
                "id": team_lead.id,
                "email": team_lead.email,
                "name": team_lead.name,
                "phone": team_lead.contact,
                "role": team_lead.role,
                "filled_the_mandatory_form": team_lead.filled_the_mandatory_form,
                "user_type": "team_lead",
                "created_at": team_lead.created_at,
            },
            "teams": team_data or [],
            "has_team": bool(team_data),
        },
        status=status.HTTP_200_OK,
    )




@api_view(["GET", "POST"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([IsTeamLead])
def arriving_details_view(request):
    """
    GET: Retrieve existing arriving details for the logged-in team lead.
    POST: Save or update arriving details for the team lead and their team under team_name.
    """
    user_email = request.user.email.lower().strip()

    if request.method == "GET":
        details = ArrivingDetails.objects.filter(team_lead_email=user_email).first()
        if not details:
            # Check by team_name if user is team lead of an AccomodationTeam
            try:
                from summit26.models import AccomodationTeam
                team = AccomodationTeam.objects.filter(team_lead_email__iexact=user_email).first()
                if team:
                    details = ArrivingDetails.objects.filter(team_name=team.team_name).first()
            except Exception:
                pass

        if not details:
            return Response(
                {"success": False, "message": "No arriving details found.", "data": None},
                status=status.HTTP_200_OK,
            )
        details.sync_members_from_summit26()
        return Response(
            {"success": True, "data": ArrivingDetailsSerializer(details).data},
            status=status.HTTP_200_OK,
        )

    # POST - Save form responses with team statistics and members stored under team_name
    data = request.data
    arrival_date = data.get("arrival_date") or data.get("arrivalDate") or ""
    arrival_time = data.get("arrival_time") or data.get("arrivalTime") or ""
    team_type = data.get("team_type") or data.get("teamType") or ""
    if team_type:
        tt_lower = str(team_type).lower().strip()
        if "school" in tt_lower:
            team_type = "School Students"
        elif "startup" in tt_lower:
            team_type = "Startups"
        elif "student" in tt_lower:
            team_type = "Students"
    if not team_type:
        team_type = "Students"
    is_details_correct = (
        data.get("is_details_correct") or data.get("isDetailsCorrect") or "Yes"
    )
    wrong_details_explanation = (
        data.get("wrong_details_explanation") or data.get("wrongDetailsExplanation") or ""
    )

    if not arrival_date or not arrival_time:
        return Response(
            {"success": False, "message": "Arrival date and time are required."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    lead_name = getattr(request.user, "name", "")
    team_name = data.get("team_name", "").strip()
    total_members = data.get("total_members", 0)
    total_males = data.get("total_males", 0)
    total_females = data.get("total_females", 0)
    members_list = data.get("members", [])

    # Auto-populate from Summit 26 AccomodationTeam if not sent or to ensure accuracy
    try:
        from summit26.models import AccomodationTeam

        team = AccomodationTeam.objects.filter(team_lead_email__iexact=user_email).prefetch_related("members").first()
        if not team and team_name:
            team = AccomodationTeam.objects.filter(team_name__iexact=team_name).prefetch_related("members").first()

        if team:
            if not team_name:
                team_name = team.team_name
            if not lead_name:
                lead_name = team.team_lead_name
            total_members = team.total_members
            total_males = team.total_males
            total_females = team.total_females
            if not members_list:
                members_list = [
                    {
                        "name": m.name,
                        "email": m.email,
                        "gender": m.gender,
                        "contact": m.contact,
                        "esummit_id": m.esummit_id or "",
                    }
                    for m in team.members.all()
                ]
    except Exception as e:
        logger.warning(f"Could not load AccomodationTeam details for {user_email}: {e}")

    if not team_name:
        team_name = f"Team_{user_email.split('@')[0]}"

    arriving_details, created = ArrivingDetails.objects.update_or_create(
        team_name=team_name,
        defaults={
            "team_lead_name": lead_name or user_email.split("@")[0],
            "team_lead_email": user_email,
            "total_members": total_members,
            "total_males": total_males,
            "total_females": total_females,
            "arrival_date": arrival_date,
            "arrival_time": arrival_time,
            "team_type": team_type,
            "is_details_correct": is_details_correct,
            "wrong_details_explanation": wrong_details_explanation,
            "members_data": members_list,
        },
    )

    # Sync ArrivingTeamMember relational rows under this team_name
    if members_list:
        arriving_details.members.all().delete()
        for m in members_list:
            ArrivingTeamMember.objects.create(
                arriving_details=arriving_details,
                name=m.get("name") or "Member",
                email=(m.get("email") or "").strip().lower(),
                gender=m.get("gender") or "Male",
                contact=m.get("contact") or "",
                esummit_id=m.get("esummit_id") or "",
            )
    else:
        arriving_details.sync_members_from_summit26(force=False)

    try:
        from .allotment_service import get_members_from_arriving_details
        get_members_from_arriving_details(arriving_details)
    except Exception as e:
        logger.warning(f"Could not sync arriving details members for {team_name}: {e}")

    # Automatically set filled_the_mandatory_form = True on TeamLead
    try:
        TeamLead.objects.filter(email__iexact=user_email).update(
            filled_the_mandatory_form=True
        )
    except Exception as e:
        logger.warning(f"Could not update TeamLead.filled_the_mandatory_form: {e}")

    # Automatically trigger room auto-allotment for this team based on arrival time & category
    try:
        from .allotment_service import run_room_auto_allotment
        run_room_auto_allotment(target_team_name=team_name)
    except Exception as e:
        logger.warning(f"Could not auto-allot rooms for {team_name}: {e}")

    return Response(
        {
            "success": True,
            "message": f"Arriving details for '{team_name}' saved successfully.",
            "data": ArrivingDetailsSerializer(arriving_details).data,
        },
        status=status.HTTP_200_OK,
    )




# NOTE: Public self-registration (team_lead_register) has been removed.
# It allowed anyone to POST to /register/ and create an account while choosing
# their own role (e.g. "Admin"), bypassing all access control. Team Leads are
# provisioned from summit26 AccomodationTeam data on first login; Admin and
# Coordie accounts must be created in the Django admin panel.


class TeamLeadViewSet(viewsets.ModelViewSet):
    # Account management (list/create/update/delete of TeamLead records, including
    # the `role` and `is_active` fields) is restricted to Admins only. Previously
    # this used IsTeamLead, which let ANY logged-in attendee patch their own record
    # and promote themselves to Admin, or deactivate real admins. The frontend does
    # not use this endpoint; Admins/Coordies are managed via the Django admin panel.
    queryset = TeamLead.objects.all().order_by("-created_at")
    serializer_class = TeamLeadSerializer
    authentication_classes = [TeamLeadJWTAuthentication]
    permission_classes = [IsAdmin]


class ArrivingDetailsViewSet(viewsets.ModelViewSet):
    queryset = ArrivingDetails.objects.all().order_by("-created_at")
    serializer_class = ArrivingDetailsSerializer
    authentication_classes = [TeamLeadJWTAuthentication]
    permission_classes = [IsTeamLead]


def parse_room_numbers(room_range_str):
    """
    Parses flexible room range strings into an ordered list of unique room numbers.
    Supports:
      - Ranges: '101-110', '110-200', '1-20'
      - Comma separated: '101, 102, 105'
      - Mixed: '101-110, 110-200, 205, 301-305'
    Deduplicates while preserving sequence of specification.
    """
    if not room_range_str:
        return []

    parts = [p.strip() for p in str(room_range_str).split(",") if p.strip()]
    rooms = []
    seen = set()

    for part in parts:
        if "-" in part:
            segments = part.split("-")
            if len(segments) == 2 and segments[0].strip().isdigit() and segments[1].strip().isdigit():
                start = int(segments[0].strip())
                end = int(segments[1].strip())
                step = 1 if start <= end else -1
                for n in range(start, end + step, step):
                    s = str(n)
                    if s not in seen:
                        seen.add(s)
                        rooms.append(s)
                continue
        # Single room number (or alphanumeric like 101A)
        if part not in seen:
            seen.add(part)
            rooms.append(part)

    return rooms


@api_view(["GET", "POST"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([IsTeamLeadOrReadOnly])
def hostels_list_view(request):
    """
    GET: List all hostels with their rooms and status counts directly from the Hostel model.
    POST: Create a new hostel with optional custom room ranges and default capacity.
    """
    if request.method == "GET":
        try:
            hostels_qs = list(Hostel.objects.all().prefetch_related("rooms").order_by("name"))
            try:
                serializer = HostelSerializer(hostels_qs, many=True)
                return Response({"success": True, "hostels": serializer.data}, status=status.HTTP_200_OK)
            except Exception as ser_err:
                logger.warning(f"HostelSerializer error: {ser_err}. Using direct dictionary fallback.", exc_info=True)

            # Bulletproof direct dictionary extraction fallback:
            hostels_data = []
            for h in hostels_qs:
                rooms_list = []
                for r in h.rooms.all():
                    rooms_list.append({
                        "id": r.id,
                        "hostel": h.id,
                        "hostel_name": h.name,
                        "room_number": str(r.room_number or ""),
                        "status": r.status or "Not Ready",
                        "capacity": getattr(r, "capacity", 2) or 2,
                        "allotted_count": getattr(r, "allotted_count", 0) or 0,
                        "remarks": getattr(r, "remarks", "") or "",
                        "created_at": r.created_at.isoformat() if getattr(r, "created_at", None) else "",
                        "updated_at": r.updated_at.isoformat() if getattr(r, "updated_at", None) else "",
                    })

                def safe_sort_key(rm):
                    num_str = str(rm["room_number"]).strip()
                    import re
                    parts = re.split(r'(\d+)', num_str)
                    return [int(p) if p.isdigit() else p.lower() for p in parts if p]

                try:
                    rooms_list.sort(key=safe_sort_key)
                except Exception:
                    rooms_list.sort(key=lambda x: str(x["room_number"]))

                tot = len(rooms_list)
                ready = sum(1 for r in rooms_list if r["status"] == "Ready")
                not_ready = tot - ready

                hostels_data.append({
                    "id": h.id,
                    "name": h.name,
                    "gender_type": getattr(h, "gender_type", "Boys") or "Boys",
                    "hostel_for": getattr(h, "hostel_for", "Students") or "Students",
                    "description": getattr(h, "description", "") or "",
                    "total_rooms": tot,
                    "ready_rooms": ready,
                    "not_ready_rooms": not_ready,
                    "rooms": rooms_list,
                    "created_at": h.created_at.isoformat() if getattr(h, "created_at", None) else "",
                    "updated_at": h.updated_at.isoformat() if getattr(h, "updated_at", None) else "",
                })

            return Response({"success": True, "hostels": hostels_data}, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error in hostels_list_view GET: {e}", exc_info=True)
            return Response(
                {"success": False, "message": f"Failed to fetch hostels: {str(e)}", "hostels": []},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    # POST - create hostel
    name = request.data.get("name", "").strip()
    if not name:
        return Response(
            {"success": False, "message": "Hostel name is required."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    gender_type = request.data.get("gender_type", "Boys")
    hostel_for = request.data.get("hostel_for", "Students")
    description = request.data.get("description", "")
    hostel, created = Hostel.objects.get_or_create(
        name=name,
        defaults={"gender_type": gender_type, "hostel_for": hostel_for, "description": description},
    )
    if not created:
        return Response(
            {"success": False, "message": "A hostel with this name already exists."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    # Room capacity and ranges
    try:
        capacity = int(request.data.get("capacity", 2))
        if capacity < 1:
            capacity = 2
    except (ValueError, TypeError):
        capacity = 2

    room_ranges = request.data.get("room_ranges", "")
    initial_rooms = request.data.get("initial_rooms", None)

    room_numbers = []
    if room_ranges:
        room_numbers = parse_room_numbers(room_ranges)
    elif initial_rooms:
        try:
            init_n = int(initial_rooms)
            if init_n > 0:
                room_numbers = [str(i) for i in range(1, init_n + 1)]
        except (ValueError, TypeError):
            pass

    for r_num in room_numbers:
        Room.objects.get_or_create(
            hostel=hostel,
            room_number=r_num,
            defaults={"status": "Not Ready", "capacity": capacity},
        )

    return Response(
        {
            "success": True,
            "message": f"Hostel '{name}' created successfully with {len(room_numbers)} room(s) (Capacity: {capacity} beds/room).",
            "hostel": HostelSerializer(hostel).data,
        },
        status=status.HTTP_201_CREATED,
    )


@api_view(["POST"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([IsTeamLead])
def create_room_view(request):
    """
    POST: Add room(s) to a hostel. Supports single room ('101') or ranges/lists ('101-110, 110-200').
    """
    hostel_id = request.data.get("hostel_id")
    room_input = str(request.data.get("room_number", "")).strip()
    room_status = request.data.get("status", "Not Ready")
    try:
        capacity = int(request.data.get("capacity", 2))
        if capacity < 1:
            capacity = 2
    except (ValueError, TypeError):
        capacity = 2

    if not hostel_id or not room_input:
        return Response(
            {"success": False, "message": "Hostel ID and room number or range are required."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        hostel = Hostel.objects.get(id=hostel_id)
    except Hostel.DoesNotExist:
        return Response(
            {"success": False, "message": "Hostel not found."},
            status=status.HTTP_404_NOT_FOUND,
        )

    room_numbers = parse_room_numbers(room_input)
    if not room_numbers:
        room_numbers = [room_input]

    valid_status = room_status if room_status in ["Ready", "Not Ready"] else "Not Ready"
    created_rooms = []
    existing_rooms = []

    for r_num in room_numbers:
        room, created = Room.objects.get_or_create(
            hostel=hostel,
            room_number=r_num,
            defaults={
                "status": valid_status,
                "capacity": capacity,
            },
        )
        if created:
            created_rooms.append(room)
        else:
            existing_rooms.append(r_num)

    if not created_rooms and existing_rooms:
        return Response(
            {
                "success": False,
                "message": f"Room(s) {', '.join(existing_rooms[:5])} already exist in {hostel.name}.",
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    msg = (
        f"Created {len(created_rooms)} room(s) in {hostel.name} with capacity {capacity}."
        if len(created_rooms) > 1
        else f"Room {created_rooms[0].room_number} added to {hostel.name} with capacity {capacity}."
    )
    if existing_rooms:
        msg += f" ({len(existing_rooms)} room(s) already existed and were skipped)."

    return Response(
        {
            "success": True,
            "message": msg,
            "count": len(created_rooms),
            "room": RoomSerializer(created_rooms[0]).data if created_rooms else None,
            "hostel": HostelSerializer(hostel).data,
        },
        status=status.HTTP_201_CREATED,
    )


@api_view(["PATCH", "POST"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([IsTeamLeadOrReadOnly])
def toggle_room_status_view(request, room_id):
    """
    PATCH/POST: Toggle or update status of a room (Ready / Not Ready).
    """
    try:
        room = Room.objects.get(id=room_id)
    except Room.DoesNotExist:
        return Response(
            {"success": False, "message": "Room not found."},
            status=status.HTTP_404_NOT_FOUND,
        )

    explicit_status = request.data.get("status")
    if explicit_status in ["Ready", "Not Ready"]:
        room.status = explicit_status
    else:
        # Toggle
        room.status = "Not Ready" if room.status == "Ready" else "Ready"

    room.save()

    return Response(
        {
            "success": True,
            "message": f"Room {room.room_number} status updated to {room.status}.",
            "room": RoomSerializer(room).data,
            "hostel": HostelSerializer(room.hostel).data,
        },
        status=status.HTTP_200_OK,
    )




@api_view(["GET", "PUT", "PATCH", "DELETE"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([IsTeamLeadOrReadOnly])
def room_detail_view(request, room_id):
    """
    GET: Retrieve room details.
    PUT/PATCH: Update room details individually (room_number, capacity, status, remarks).
    DELETE: Delete room.
    """
    try:
        room = Room.objects.get(id=room_id)
    except Room.DoesNotExist:
        return Response(
            {"success": False, "message": "Room not found."},
            status=status.HTTP_404_NOT_FOUND,
        )

    hostel = room.hostel

    if request.method == "DELETE":
        room_num = room.room_number
        room.delete()
        return Response(
            {
                "success": True,
                "message": f"Room {room_num} deleted successfully.",
                "hostel": HostelSerializer(hostel).data,
            },
            status=status.HTTP_200_OK,
        )

    if request.method in ["PUT", "PATCH"]:
        new_room_number = request.data.get("room_number")
        if new_room_number is not None:
            new_room_number = str(new_room_number).strip()
            if not new_room_number:
                return Response(
                    {"success": False, "message": "Room number cannot be empty."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if (
                Room.objects.filter(hostel=hostel, room_number=new_room_number)
                .exclude(id=room.id)
                .exists()
            ):
                return Response(
                    {
                        "success": False,
                        "message": f"Room {new_room_number} already exists in {hostel.name}.",
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            room.room_number = new_room_number

        new_capacity = request.data.get("capacity")
        if new_capacity is not None:
            try:
                cap = int(new_capacity)
                if cap >= 1:
                    room.capacity = cap
            except (ValueError, TypeError):
                pass

        new_status = request.data.get("status")
        if new_status in ["Ready", "Not Ready"]:
            room.status = new_status

        new_remarks = request.data.get("remarks")
        if new_remarks is not None:
            room.remarks = str(new_remarks).strip()

        room.save()

        return Response(
            {
                "success": True,
                "message": f"Room {room.room_number} updated successfully.",
                "room": RoomSerializer(room).data,
                "hostel": HostelSerializer(hostel).data,
            },
            status=status.HTTP_200_OK,
        )

    # GET
    return Response(
        {"success": True, "room": RoomSerializer(room).data},
        status=status.HTTP_200_OK,
    )




# Backward-compatible alias
delete_room_view = room_detail_view


@api_view(["GET"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([IsTeamLeadOrReadOnly])
def room_allotments_view(request):
    """
    GET: List all teams sorted by arrival time (earliest arrivals first)
    with all member details, assigned hostel, and assigned room.
    """
    try:
        from .allotment_service import get_team_allotments_grouped
        data = get_team_allotments_grouped()
        return Response(data, status=status.HTTP_200_OK)
    except Exception as e:
        logger.error(f"Error in room_allotments_view: {e}", exc_info=True)
        return Response(
            {"success": False, "message": f"Failed to fetch room allotments: {str(e)}", "teams": []},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@api_view(["POST"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([IsTeamLead])
def run_auto_allotment_view(request):
    """
    POST: Run or re-run automated room allotment across all teams based on:
    1. Increasing order of arrival time (earliest first).
    2. Category matching (Students, School Students, Startups).
    3. Boys to Boys hostels, Girls to Girls hostels.
    4. Only rooms with status == 'Ready' and capacity available.
    """
    try:
        from .allotment_service import run_room_auto_allotment, get_team_allotments_grouped
        force = bool(request.data.get("force", True))
        result = run_room_auto_allotment(force=force)
        data = get_team_allotments_grouped()

        msg = (
            f"Auto-allotment finished: {result.get('total_allotted', 0)} member(s) allotted, "
            f"{result.get('total_pending', 0)} pending ready rooms across {result.get('teams_processed', 0)} team(s)."
        )
        return Response(
            {
                "success": True,
                "message": msg,
                "result": result,
                "allotments": data,
            },
            status=status.HTTP_200_OK,
        )
    except Exception as e:
        logger.error(f"Error in run_auto_allotment_view: {e}", exc_info=True)
        return Response(
            {"success": False, "message": f"Auto-allotment failed: {str(e)}"},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@api_view(["POST"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([IsAdmin])
def manual_assign_room_view(request):
    """
    POST (Admin only): Manually move a team member, or all same-gender members of a
    team, into a chosen room. Rejected if it breaks an allotment rule (gender,
    hostel category, room ready, capacity, one hostel per gender per team, locked team).

    Body: {
      "team_name": "...",
      "room_id": 12,
      "move_group": false,
      "member": {"member_name", "member_email", "member_gender", "member_contact",
                 "esummit_id", "hostel_name", "room_number"}
    }
    """
    from .allotment_service import (
        ManualAllotmentError,
        manual_assign_member,
        get_team_allotments_grouped,
    )

    try:
        moved = manual_assign_member(
            team_name=request.data.get("team_name"),
            member_ref=request.data.get("member") or {},
            room_id=request.data.get("room_id"),
            move_group=bool(request.data.get("move_group", False)),
        )
    except ManualAllotmentError as e:
        return Response(
            {"success": False, "message": e.message, "code": e.code},
            status=status.HTTP_400_BAD_REQUEST,
        )
    except Exception as e:
        logger.error(f"Error in manual_assign_room_view: {e}", exc_info=True)
        return Response(
            {"success": False, "message": f"Failed to change room: {str(e)}"},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    if len(moved) == 1:
        msg = f"{moved[0]['name']} moved to {moved[0]['hostel']} Room {moved[0]['room']}."
    else:
        rooms = ", ".join(sorted({str(m["room"]) for m in moved}))
        msg = f"{len(moved)} members moved to {moved[0]['hostel']} (Room {rooms})."

    try:
        data = get_team_allotments_grouped()
    except Exception as e:
        logger.error(f"Error reloading allotments after manual change: {e}", exc_info=True)
        data = None

    return Response(
        {"success": True, "message": msg, "moved": moved, "allotments": data},
        status=status.HTTP_200_OK,
    )


# ==============================================================================
# HOSPITALITY DESK QUEUE & TOKEN ALLOCATION ENDPOINTS
# ==============================================================================

HOSPI_DESK_QR_CODE = "SUMMIT26_HOSPI_DESK_CHECKIN"


@api_view(["POST"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([IsTeamLead])
def scan_queue_qr_view(request):
    """
    POST: Attendee Team Lead scans the physical QR at the hospitality desk.
    Rules:
    1. Only logged-in Team Leads can scan.
    2. Mandatory Arrival Details form must be filled first.
    3. If team size > 10 members -> Window 3 (W3-1, W3-2, ...).
    4. If team size <= 10 members -> Alternating round-robin between Window 1 (W1) and Window 2 (W2).
    5. Tokens run continuously throughout the summit.
    6. Preserves existing token if already generated for this team.
    """
    try:
        scanned_code = (request.data.get("qr_code") or request.data.get("code") or "").strip()
        if scanned_code != HOSPI_DESK_QR_CODE:
            return Response(
                {
                    "success": False,
                    "message": "Invalid QR code. Please scan the official Summit 26 Hospitality Desk QR code.",
                    "code": "INVALID_QR",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        lead_email = (request.user.email or "").lower().strip()

        # Check prerequisite: Mandatory Arrival Details must be filled
        arriving_details = ArrivingDetails.objects.filter(team_lead_email__iexact=lead_email).first()
        if not arriving_details:
            return Response(
                {
                    "success": False,
                    "message": "Please fill out and submit the Mandatory Accommodation Form before scanning the hospitality desk QR.",
                    "code": "MANDATORY_FORM_REQUIRED",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Check if this team already has an allocated token
        existing_token = HospiQueueToken.objects.filter(
            team_name__iexact=arriving_details.team_name
        ).first()
        if not existing_token:
            existing_token = HospiQueueToken.objects.filter(
                team_lead_email__iexact=lead_email
            ).first()

        if existing_token:
            return Response(
                {
                    "success": True,
                    "message": f"Your team already has an active queue token: {existing_token.token_string}",
                    "token": existing_token.token_string,
                    "window": existing_token.window,
                    "sequence": existing_token.window_sequence,
                    "status": existing_token.status,
                    "team_name": existing_token.team_name,
                    "total_members": existing_token.total_members,
                    "created_at": existing_token.created_at.isoformat() if existing_token.created_at else "",
                    "already_existed": True,
                },
                status=status.HTTP_200_OK,
            )

        # Atomically allocate next token
        from django.db import transaction

        with transaction.atomic():
            counter = HospiQueueCounter.objects.select_for_update().first()
            if not counter:
                counter, _ = HospiQueueCounter.objects.select_for_update().get_or_create(id=1)

            # Double-check inside lock in case of simultaneous duplicate requests from same team
            double_check_token = HospiQueueToken.objects.filter(
                team_name__iexact=arriving_details.team_name
            ).first()
            if double_check_token:
                return Response(
                    {
                        "success": True,
                        "message": f"Your team already has an active queue token: {double_check_token.token_string}",
                        "token": double_check_token.token_string,
                        "window": double_check_token.window,
                        "sequence": double_check_token.window_sequence,
                        "status": double_check_token.status,
                        "team_name": double_check_token.team_name,
                        "total_members": double_check_token.total_members,
                        "created_at": double_check_token.created_at.isoformat() if double_check_token.created_at else "",
                        "already_existed": True,
                    },
                    status=status.HTTP_200_OK,
                )

            total_members = arriving_details.total_members or 1

            if total_members > 10:
                # Rule: More than 10 members -> Window 3
                counter.w3_counter += 1
                window = "W3"
                seq = counter.w3_counter
                token_str = f"W3-{seq}"
            else:
                # Rule: Up to 10 members -> Alternating between W1 and W2
                if counter.last_regular_window == "W2":
                    counter.w1_counter += 1
                    window = "W1"
                    seq = counter.w1_counter
                    token_str = f"W1-{seq}"
                    counter.last_regular_window = "W1"
                else:
                    counter.w2_counter += 1
                    window = "W2"
                    seq = counter.w2_counter
                    token_str = f"W2-{seq}"
                    counter.last_regular_window = "W2"

            counter.save()

            token_obj = HospiQueueToken.objects.create(
                team_name=arriving_details.team_name,
                team_lead_name=arriving_details.team_lead_name or request.user.name or "",
                team_lead_email=lead_email,
                total_members=total_members,
                window=window,
                window_sequence=seq,
                token_string=token_str,
                status="LOCKED",
            )

        return Response(
            {
                "success": True,
                "message": f"Queue token {token_str} allocated successfully for {window}!",
                "token": token_str,
                "window": window,
                "sequence": seq,
                "status": "LOCKED",
                "team_name": token_obj.team_name,
                "total_members": total_members,
                "created_at": token_obj.created_at.isoformat(),
                "already_existed": False,
            },
            status=status.HTTP_201_CREATED,
        )

    except Exception as e:
        logger.error(f"Error in scan_queue_qr_view: {e}", exc_info=True)
        return Response(
            {"success": False, "message": f"Failed to generate queue token: {str(e)}"},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@api_view(["GET"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([IsTeamLead])
def get_my_queue_token_view(request):
    """
    GET: Retrieve the active queue token and status for the logged-in team lead.
    """
    try:
        lead_email = (request.user.email or "").lower().strip()
        token = HospiQueueToken.objects.filter(team_lead_email__iexact=lead_email).first()

        if not token:
            arriving = ArrivingDetails.objects.filter(team_lead_email__iexact=lead_email).first()
            if arriving:
                token = HospiQueueToken.objects.filter(team_name__iexact=arriving.team_name).first()

        if not token:
            return Response(
                {"success": True, "has_token": False, "token": None},
                status=status.HTTP_200_OK,
            )

        members_data = []
        if token.status == "UNLOCKED":
            members_qs = RoomAllotmentMember.objects.filter(
                allotment__team_name__iexact=token.team_name
            )
            for m in members_qs:
                members_data.append({
                    "name": m.member_name,
                    "gender": m.member_gender,
                    "contact": m.member_contact,
                    "esummit_id": m.esummit_id,
                    "hostel_name": m.hostel_name or "Pending Allotment",
                    "room_number": m.room_number or "-",
                    "status": m.status,
                })

        counter = HospiQueueCounter.objects.first()
        serving_dict = {}
        if counter:
            serving_dict = {
                "W1": {
                    "window": "W1",
                    "window_label": "Window 1",
                    "subtitle": "Teams up to 10 members",
                    "current_number": counter.w1_serving_token,
                    "token_string": f"W1-{counter.w1_serving_token}",
                    "total_issued": counter.w1_counter,
                },
                "W2": {
                    "window": "W2",
                    "window_label": "Window 2",
                    "subtitle": "Teams up to 10 members",
                    "current_number": counter.w2_serving_token,
                    "token_string": f"W2-{counter.w2_serving_token}",
                    "total_issued": counter.w2_counter,
                },
                "W3": {
                    "window": "W3",
                    "window_label": "Window 3",
                    "subtitle": "Large Teams (11+ members)",
                    "current_number": counter.w3_serving_token,
                    "token_string": f"W3-{counter.w3_serving_token}",
                    "total_issued": counter.w3_counter,
                },
            }

        return Response(
            {
                "success": True,
                "has_token": True,
                "token": token.token_string,
                "window": token.window,
                "sequence": token.window_sequence,
                "status": token.status,
                "team_name": token.team_name,
                "total_members": token.total_members,
                "created_at": token.created_at.isoformat() if token.created_at else "",
                "unlocked_at": token.unlocked_at.isoformat() if token.unlocked_at else None,
                "members": members_data,
                "serving": serving_dict,
            },
            status=status.HTTP_200_OK,
        )
    except Exception as e:
        logger.error(f"Error in get_my_queue_token_view: {e}", exc_info=True)
        return Response(
            {"success": False, "message": str(e), "has_token": False},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@api_view(["GET"])
@permission_classes([AllowAny])
def get_hospi_desk_qr_view(request):
    """
    GET: Public endpoint returning the official hospitality desk QR payload and window info.
    Used by the Admin Dashboard to render the printable QR poster.
    """
    return Response(
        {
            "success": True,
            "qr_payload": HOSPI_DESK_QR_CODE,
            "event": "E-Cell IIT Bombay Summit '26",
            "title": "Hospitality Registration & Room Allotment Desk",
            "instruction": "Scan with your Hospitality Portal camera to receive your Window & Token Number.",
            "windows": [
                {"code": "W1", "title": "Window 1", "desc": "Teams up to 10 members"},
                {"code": "W2", "title": "Window 2", "desc": "Teams up to 10 members"},
                {"code": "W3", "title": "Window 3", "desc": "Large Teams (11+ members)"},
            ],
        },
        status=status.HTTP_200_OK,
    )


# ==============================================================================
# COORDIE & ADMIN DESK QUEUE MANAGEMENT ENDPOINTS
# ==============================================================================

@api_view(["GET"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([IsCoordieOrAdmin])
def coordie_queue_view(request):
    """
    GET: Returns all queue tokens in sequential order for a specific window (W1, W2, or W3).
    Includes full team details (lead name, lead email, contact) and member room allotments.
    """
    try:
        from collections import defaultdict
        from django.db.models import Count, Q

        target_window = (request.query_params.get("window") or "W1").upper().strip()
        if target_window not in ["W1", "W2", "W3"]:
            target_window = "W1"

        # Consolidated counts — 2 aggregate queries instead of 6 separate ones
        all_counts = HospiQueueToken.objects.values("window").annotate(
            total=Count("id"),
            pending=Count("id", filter=Q(status="LOCKED")),
        )
        counts = {
            "W1_pending": 0, "W1_total": 0,
            "W2_pending": 0, "W2_total": 0,
            "W3_pending": 0, "W3_total": 0,
        }
        for row in all_counts:
            w = row["window"]
            counts[f"{w}_pending"] = row["pending"]
            counts[f"{w}_total"] = row["total"]

        tokens_qs = HospiQueueToken.objects.filter(window=target_window).order_by("window_sequence")

        # Only load contacts for emails that appear in this window's tokens
        token_emails = set()
        token_team_names = set()
        tokens_list_raw = list(tokens_qs)
        for t in tokens_list_raw:
            if t.team_lead_email:
                token_emails.add(t.team_lead_email.lower().strip())
            if t.team_name:
                token_team_names.add(t.team_name.strip())

        # Filtered contact lookup — only emails in this window
        lead_contacts = {}
        if token_emails:
            lead_contacts = {
                tl.email.lower().strip(): tl.contact
                for tl in TeamLead.objects.filter(email__in=token_emails).only("email", "contact") if tl.contact
            }

        # Filtered member allotments — only teams in this window
        members_by_team = defaultdict(list)
        if token_team_names:
            for m in RoomAllotmentMember.objects.filter(
                allotment__team_name__in=token_team_names
            ).select_related("allotment"):
                if m.allotment:
                    t_key = m.allotment.team_name.lower().strip()
                    members_by_team[t_key].append({
                        "name": m.member_name,
                        "gender": m.member_gender,
                        "contact": m.member_contact,
                        "esummit_id": m.esummit_id,
                        "hostel_name": m.hostel_name or "Waiting for Ready Room",
                        "room_number": m.room_number or "-",
                        "status": m.status,
                    })

        token_list = []
        for t in tokens_list_raw:
            t_key = t.team_name.lower().strip()
            lead_email_key = (t.team_lead_email or "").lower().strip()
            contact_str = lead_contacts.get(lead_email_key, "")
            members = members_by_team.get(t_key, [])

            token_list.append({
                "id": t.id,
                "token": t.token_string,
                "window": t.window,
                "sequence": t.window_sequence,
                "status": t.status,
                "team_name": t.team_name,
                "team_lead_name": t.team_lead_name,
                "team_lead_email": t.team_lead_email,
                "team_lead_contact": contact_str,
                "total_members": t.total_members,
                "created_at": t.created_at.isoformat() if t.created_at else "",
                "unlocked_at": t.unlocked_at.isoformat() if t.unlocked_at else None,
                "members": members,
            })

        return Response({
            "success": True,
            "window": target_window,
            "counts": counts,
            "tokens": token_list,
        }, status=status.HTTP_200_OK)
    except Exception as e:
        logger.error(f"Error in coordie_queue_view: {e}", exc_info=True)
        return Response({"success": False, "message": str(e), "tokens": []}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(["POST"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([IsCoordieOrAdmin])
def coordie_mark_present_view(request):
    """
    POST: Marks the team as present at their token number.
    Unlocks their room details in the attendee portal, updates status to UNLOCKED.
    """
    try:
        from django.utils import timezone
        from django.db import transaction

        token_id = request.data.get("token_id")
        team_name = request.data.get("team_name")

        token = None
        if token_id:
            token = HospiQueueToken.objects.filter(id=token_id).first()
        elif team_name:
            token = HospiQueueToken.objects.filter(team_name__iexact=team_name.strip()).first()

        if not token:
            return Response({"success": False, "message": "Queue token not found."}, status=status.HTTP_404_NOT_FOUND)

        # Guard: a team can only be checked in once EVERY member has a ready room.
        # Checking in freezes the whole team's allotment permanently, so a team that
        # is only partially housed (some members still Pending) must not be marked
        # present — otherwise those members would be locked with no room. The coordie
        # sees a popup and should wait for rooms to be readied / re-run allotment.
        team_members_qs = RoomAllotmentMember.objects.filter(
            allotment__team_name__iexact=token.team_name
        )
        total_members = team_members_qs.count()
        housed_members = team_members_qs.filter(
            status__in=["Allotted", "Checked In"], room__isnull=False
        ).count()

        if total_members == 0 or housed_members < total_members:
            pending_members = total_members - housed_members
            return Response(
                {
                    "success": False,
                    "message": (
                        "Rooms are not ready for this team yet. "
                        f"{housed_members} of {total_members} member(s) have a room; "
                        f"{pending_members if total_members else 'all'} still pending. "
                        "Please ready/allot rooms for the whole team before marking present."
                    ),
                    "code": "ROOMS_NOT_READY",
                    "total_members": total_members,
                    "housed_members": housed_members,
                    "pending_members": pending_members if total_members else None,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Atomic transaction to prevent partial updates on concurrent requests
        with transaction.atomic():
            token.status = "UNLOCKED"
            token.unlocked_at = timezone.now()
            token.save()

            # Mark room allotment status as Checked In (every member is housed here)
            RoomAllotmentMember.objects.filter(allotment__team_name__iexact=token.team_name).update(status="Checked In")
            RoomAllotment.objects.filter(team_name__iexact=token.team_name).update(status="Checked In")

        return Response({
            "success": True,
            "message": f"Team '{token.team_name}' ({token.token_string}) marked present! Room details unlocked.",
            "token": token.token_string,
            "status": "UNLOCKED",
        }, status=status.HTTP_200_OK)
    except Exception as e:
        logger.error(f"Error in coordie_mark_present_view: {e}", exc_info=True)
        return Response({"success": False, "message": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(["POST"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([IsCoordieOrAdmin])
def coordie_mark_absent_view(request):
    """
    POST: Marks the team as not present at their token number.
    Automatically moves this team to the end of their window's queue by assigning
    them the upcoming token number, and advances the window counter.
    """
    try:
        from django.db import transaction

        token_id = request.data.get("token_id")
        team_name = request.data.get("team_name")

        token = None
        if token_id:
            token = HospiQueueToken.objects.filter(id=token_id).first()
        elif team_name:
            token = HospiQueueToken.objects.filter(team_name__iexact=team_name.strip()).first()

        if not token:
            return Response({"success": False, "message": "Queue token not found."}, status=status.HTTP_404_NOT_FOUND)

        old_token_str = token.token_string
        target_window = token.window

        with transaction.atomic():
            counter = HospiQueueCounter.objects.select_for_update().first()
            if not counter:
                counter, _ = HospiQueueCounter.objects.select_for_update().get_or_create(id=1)

            if target_window == "W1":
                counter.w1_counter += 1
                new_seq = counter.w1_counter
            elif target_window == "W2":
                counter.w2_counter += 1
                new_seq = counter.w2_counter
            else: # W3
                counter.w3_counter += 1
                new_seq = counter.w3_counter

            counter.save()

            new_token_str = f"{target_window}-{new_seq}"
            token.window_sequence = new_seq
            token.token_string = new_token_str
            token.status = "LOCKED"
            token.save()

        return Response({
            "success": True,
            "message": f"Team '{token.team_name}' was not present. Re-queued from {old_token_str} to new token {new_token_str} at the end of {target_window}.",
            "old_token": old_token_str,
            "new_token": new_token_str,
            "window": target_window,
            "status": "LOCKED",
        }, status=status.HTTP_200_OK)
    except Exception as e:
        logger.error(f"Error in coordie_mark_absent_view: {e}", exc_info=True)
        return Response({"success": False, "message": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


# ==============================================================================
# LIVE WINDOW SERVING TOKEN DISPLAY & UPDATE ENDPOINTS
# ==============================================================================

@api_view(["GET"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([AllowAny])
def get_serving_tokens_view(request):
    """
    GET: Returns the currently active/serving token numbers for all 3 windows (W1, W2, W3).
    Includes the window code and normal integer (e.g., W1-5, W2-3, W3-1), plus active team details if any.
    Publicly accessible so attendees, coordies, and admins can view the live token screen.
    """
    try:
        counter = HospiQueueCounter.objects.first()
        if not counter:
            counter, _ = HospiQueueCounter.objects.get_or_create(id=1)

        w1_token_str = f"W1-{counter.w1_serving_token}"
        w2_token_str = f"W2-{counter.w2_serving_token}"
        w3_token_str = f"W3-{counter.w3_serving_token}"

        # Batch all 3 token lookups into 1 query instead of 3 separate queries
        token_strings = [w1_token_str, w2_token_str, w3_token_str]
        token_map = {}
        for t in HospiQueueToken.objects.filter(token_string__in=token_strings).only(
            "token_string", "team_name", "team_lead_name", "total_members", "status"
        ):
            token_map[t.token_string] = {
                "team_name": t.team_name,
                "team_lead_name": t.team_lead_name,
                "total_members": t.total_members,
                "status": t.status,
            }

        data = {
            "success": True,
            "serving": {
                "W1": {
                    "window": "W1",
                    "window_label": "Window 1",
                    "subtitle": "Teams up to 10 members",
                    "current_number": counter.w1_serving_token,
                    "token_string": w1_token_str,
                    "total_issued": counter.w1_counter,
                    "current_team": token_map.get(w1_token_str),
                },
                "W2": {
                    "window": "W2",
                    "window_label": "Window 2",
                    "subtitle": "Teams up to 10 members",
                    "current_number": counter.w2_serving_token,
                    "token_string": w2_token_str,
                    "total_issued": counter.w2_counter,
                    "current_team": token_map.get(w2_token_str),
                },
                "W3": {
                    "window": "W3",
                    "window_label": "Window 3",
                    "subtitle": "Large Teams (11+ members)",
                    "current_number": counter.w3_serving_token,
                    "token_string": w3_token_str,
                    "total_issued": counter.w3_counter,
                    "current_team": token_map.get(w3_token_str),
                },
            },
            "updated_at": counter.updated_at.isoformat() if counter.updated_at else None,
        }
        return Response(data, status=status.HTTP_200_OK)
    except Exception as e:
        logger.error(f"Error in get_serving_tokens_view: {e}", exc_info=True)
        return Response({"success": False, "message": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(["POST"])
@authentication_classes([TeamLeadJWTAuthentication])
@permission_classes([IsCoordieOrAdmin])
def update_serving_token_view(request):
    """
    POST: Allows any coordinator or admin to change the currently serving token number for any window.
    Payload:
      - window: "W1" | "W2" | "W3" (required)
      - action: "increment" | "decrement" | "set" (default: "set")
      - token_number: integer (required when action == "set")
    """
    try:
        from django.db import transaction

        window = (request.data.get("window") or "").upper().strip()
        if window not in ["W1", "W2", "W3"]:
            return Response(
                {"success": False, "message": "Invalid window. Must be W1, W2, or W3."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        action = (request.data.get("action") or "set").lower().strip()
        raw_token_num = request.data.get("token_number")

        with transaction.atomic():
            counter = HospiQueueCounter.objects.select_for_update().first()
            if not counter:
                counter, _ = HospiQueueCounter.objects.select_for_update().get_or_create(id=1)

            current_val = getattr(counter, f"{window.lower()}_serving_token", 1)

            if action == "increment":
                new_val = current_val + 1
            elif action == "decrement":
                new_val = max(1, current_val - 1)
            elif action == "set":
                if raw_token_num is None:
                    return Response(
                        {"success": False, "message": "token_number is required for 'set' action."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                try:
                    new_val = int(raw_token_num)
                    if new_val < 1:
                        return Response(
                            {"success": False, "message": "Token number must be 1 or greater."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                except (ValueError, TypeError):
                    return Response(
                        {"success": False, "message": "Token number must be a valid integer."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            else:
                return Response(
                    {"success": False, "message": "Invalid action. Must be 'increment', 'decrement', or 'set'."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            setattr(counter, f"{window.lower()}_serving_token", new_val)
            counter.save()

        token_str = f"{window}-{new_val}"
        return Response({
            "success": True,
            "message": f"{window} active token updated to {token_str}.",
            "window": window,
            "current_number": new_val,
            "token_string": token_str,
            "serving": {
                "W1": {
                    "window": "W1",
                    "window_label": "Window 1",
                    "subtitle": "Teams up to 10 members",
                    "current_number": counter.w1_serving_token,
                    "token_string": f"W1-{counter.w1_serving_token}",
                    "total_issued": counter.w1_counter,
                },
                "W2": {
                    "window": "W2",
                    "window_label": "Window 2",
                    "subtitle": "Teams up to 10 members",
                    "current_number": counter.w2_serving_token,
                    "token_string": f"W2-{counter.w2_serving_token}",
                    "total_issued": counter.w2_counter,
                },
                "W3": {
                    "window": "W3",
                    "window_label": "Window 3",
                    "subtitle": "Large Teams (11+ members)",
                    "current_number": counter.w3_serving_token,
                    "token_string": f"W3-{counter.w3_serving_token}",
                    "total_issued": counter.w3_counter,
                },
            }
        }, status=status.HTTP_200_OK)
    except Exception as e:
        logger.error(f"Error in update_serving_token_view: {e}", exc_info=True)
        return Response({"success": False, "message": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)




