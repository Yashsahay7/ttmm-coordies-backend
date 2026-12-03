import logging
import re
import json
from datetime import datetime
from django.utils import timezone
from .models import (
    ArrivingDetails,
    ArrivingTeamMember,
    Hostel,
    Room,
    RoomAllotment,
    RoomAllotmentMember,
)

logger = logging.getLogger(__name__)


def parse_arrival_datetime(date_str, time_str):
    """
    Parses flexible human-readable arrival date and time strings into a timezone-aware datetime.
    Supports formats like '10th December 2026', '10 Dec 2026', '2026-12-10', '10/12/2026'
    with time like '02:03', '14:30', '2:30 PM', etc.
    """
    if not date_str:
        return None

    # Strip ordinal suffixes: e.g. "10th December 2026" -> "10 December 2026"
    clean_date = re.sub(r'(\d+)(st|nd|rd|th)', r'\1', str(date_str).strip(), flags=re.IGNORECASE)
    clean_time = str(time_str).strip() if time_str else "00:00"

    # Extract hours and minutes
    h, m = 0, 0
    time_match = re.search(r'(\d{1,2}):(\d{2})', clean_time)
    if time_match:
        h = int(time_match.group(1))
        m = int(time_match.group(2))
        # Handle 12-hour AM/PM if present
        time_lower = clean_time.lower()
        if "pm" in time_lower and h < 12:
            h += 12
        elif "am" in time_lower and h == 12:
            h = 0

    date_formats = [
        "%d %B %Y",
        "%d %b %Y",
        "%Y-%m-%d",
        "%d-%m-%Y",
        "%d/%m/%Y",
        "%m/%d/%Y",
        "%B %d, %Y",
        "%b %d, %Y",
    ]

    for fmt in date_formats:
        try:
            dt = datetime.strptime(clean_date, fmt)
            dt = dt.replace(hour=h, minute=m)
            return timezone.make_aware(dt) if timezone.is_naive(dt) else dt
        except (ValueError, TypeError):
            continue

    try:
        from dateutil import parser as date_parser
        dt = date_parser.parse(clean_date, dayfirst=True)
        dt = dt.replace(hour=h, minute=m)
        return timezone.make_aware(dt) if timezone.is_naive(dt) else dt
    except Exception:
        pass

    return None


def normalize_gender(raw_gender):
    """
    Normalizes gender string strictly to 'Male' or 'Female'.
    """
    g = str(raw_gender or "").strip().lower()
    if g in ["female", "fem", "f", "girl", "woman", "girls", "women"]:
        return "Female"
    if any(prefix in g for prefix in ["fem", "girl", "woman"]):
        return "Female"
    return "Male"


def room_sort_key(room):
    """
    Natural numerical sort key for room numbers to order neighbouring rooms sequentially:
    e.g. Room 101 -> 102 -> 103 -> 104 -> 201 -> 202.
    """
    r_str = str(getattr(room, "room_number", room)).strip()
    parts = re.split(r'(\d+)', r_str)
    return [int(p) if p.isdigit() else p.lower() for p in parts if p]


def get_members_from_arriving_details(ad):
    """
    Extracts the complete, authoritative list of all team members for an ArrivingDetails record.
    Unifies data across:
      1. ad.members_data (JSON field)
      2. ad.members.all() (ArrivingTeamMember relational models)
      3. summit26 AccomodationTeam (if exists and has members)
      4. ad.total_members / team_lead

    Guarantees:
      - NEVER skips or merges members even if two members have the exact same name, email, or details.
      - Keeps relational ArrivingTeamMember records and counts in sync.
    """
    if not ad:
        return []

    # 1. Parse JSONField members_data
    raw_md = getattr(ad, "members_data", None)
    md_list = []
    if raw_md:
        if isinstance(raw_md, str) and raw_md.strip():
            try:
                parsed = json.loads(raw_md)
                if isinstance(parsed, list):
                    md_list = parsed
                elif isinstance(parsed, dict) and "members" in parsed and isinstance(parsed["members"], list):
                    md_list = parsed["members"]
            except Exception:
                pass
        elif isinstance(raw_md, list):
            md_list = raw_md
        elif isinstance(raw_md, dict) and "members" in raw_md and isinstance(raw_md["members"], list):
            md_list = raw_md["members"]

    # 2. Relational ArrivingTeamMember records
    rel_members = []
    try:
        rel_members = list(ad.members.all().order_by("id"))
    except Exception:
        pass

    # 3. Summit 26 AccomodationTeam members
    s26_members = []
    try:
        from summit26.models import AccomodationTeam
        s26_team = None
        if ad.team_name:
            s26_team = AccomodationTeam.objects.filter(team_name__iexact=ad.team_name.strip()).prefetch_related("members").first()
        if not s26_team and ad.team_lead_email:
            s26_team = AccomodationTeam.objects.filter(team_lead_email__iexact=ad.team_lead_email.strip()).prefetch_related("members").first()
        if s26_team:
            s26_members = list(s26_team.members.all().order_by("id"))
    except Exception:
        pass

    def std_member(m, db_id=0):
        if isinstance(m, dict):
            n = str(m.get("name") or m.get("member_name") or m.get("fullName") or "").strip()
            e = str(m.get("email") or m.get("member_email") or "").strip().lower()
            g = normalize_gender(m.get("gender") or m.get("member_gender") or "Male")
            c = str(m.get("contact") or m.get("member_contact") or m.get("phone") or m.get("phoneNumber") or "").strip()
            es = str(m.get("esummit_id") or m.get("esummitId") or "").strip()
            return {"name": n or "Team Member", "email": e, "gender": g, "contact": c, "esummit_id": es, "db_id": m.get("db_id") or db_id}
        else:
            n = str(getattr(m, "name", "") or "").strip()
            e = str(getattr(m, "email", "") or "").strip().lower()
            g = normalize_gender(getattr(m, "gender", "Male"))
            c = str(getattr(m, "contact", "") or "").strip()
            es = str(getattr(m, "esummit_id", "") or "").strip()
            return {"name": n or "Team Member", "email": e, "gender": g, "contact": c, "esummit_id": es, "db_id": getattr(m, "id", 0) or db_id}

    # Gather available member lists without skipping any entries
    sources = []
    if md_list:
        sources.append([std_member(m) for m in md_list if isinstance(m, dict) and (m.get("name") or m.get("email") or m.get("contact"))])
    if rel_members:
        sources.append([std_member(rm) for rm in rel_members])
    if s26_members:
        sources.append([std_member(sm) for sm in s26_members])

    # Pick the source with the maximum count of members
    combined = list(max(sources, key=len)) if sources else []

    lead_name = (ad.team_lead_name or ad.team_name or "").strip()
    lead_email = (ad.team_lead_email or "").strip().lower()

    # If we have NO member data at all, fall back to a single record for the team
    # lead so the team is at least represented. Gender is genuinely unknown here,
    # so this is the only place a default is unavoidable.
    if not combined:
        combined.append({
            "name": lead_name or "Team Lead",
            "email": lead_email,
            "gender": "Male",
            "contact": "",
            "esummit_id": "",
            "db_id": 0,
        })

    # NOTE: We deliberately do NOT fabricate extra "Team Member N" rows to pad the
    # list up to ad.total_members. Doing so invented phantom members — defaulted to
    # "Male" — who were given real beds. If the headcount was really female, that
    # pushed girls toward a Boys hostel and wasted boys beds. We allot only the real
    # members we actually have; total_members is recomputed below to match them, so
    # a mismatch surfaces as "fewer known members" (a data-entry gap to fix) rather
    # than as silently mis-gendered occupants.

    # Synchronize relational ArrivingTeamMember records and ArrivingDetails fields
    try:
        if getattr(ad, "pk", None):
            if len(rel_members) != len(combined) or not rel_members:
                ad.members.all().delete()
                for m in combined:
                    created_row = ArrivingTeamMember.objects.create(
                        arriving_details=ad,
                        name=m["name"],
                        email=m["email"],
                        gender=m["gender"],
                        contact=m["contact"],
                        esummit_id=m["esummit_id"],
                    )
                    m["db_id"] = created_row.id

            clean_members_data = [
                {
                    "name": m["name"],
                    "email": m["email"],
                    "gender": m["gender"],
                    "contact": m["contact"],
                    "esummit_id": m["esummit_id"],
                }
                for m in combined
            ]
            males = sum(1 for m in combined if m["gender"] == "Male")
            females = len(combined) - males
            if ad.total_members != len(combined) or ad.total_males != males or ad.total_females != females or ad.members_data != clean_members_data:
                ArrivingDetails.objects.filter(pk=ad.pk).update(
                    total_members=len(combined),
                    total_males=males,
                    total_females=females,
                    members_data=clean_members_data,
                )
                ad.total_members = len(combined)
                ad.total_males = males
                ad.total_females = females
                ad.members_data = clean_members_data
    except Exception as e:
        logger.warning(f"Error syncing relational members for {ad.team_name}: {e}")

    return combined


def build_rooms_summary(members_res):
    """
    Builds a concise summary string of allotted rooms for a team.
    e.g. "hostel5: Room 100 (2); hostel8: Room 100 (1)"
    """
    counts = {}
    for m in members_res:
        if m.get("status") == "Allotted" and m.get("hostel_name") and m.get("room_number"):
            key = f"{m['hostel_name']}: Room {m['room_number']}"
            counts[key] = counts.get(key, 0) + 1
    if not counts:
        return "Pending ready rooms"
    return "; ".join(f"{k} ({v})" if v > 1 else f"{k} (1)" for k, v in counts.items())


def save_member_allotment(group, m, hostel=None, room=None, status="Allotted", remarks=""):
    """
    Prepares a clean allotment dictionary for a team member.
    Guarantees that females ONLY get Girls hostels, and males ONLY get Boys hostels.
    """
    t_name = group["team_name"].strip()
    mem_gender = normalize_gender(m.get("gender", "Male"))
    target_hostel_type = "Girls" if mem_gender == "Female" else "Boys"

    # Strict gender-hostel boundary guard:
    # A female must NEVER be allotted to a Boys hostel, and a male must NEVER be allotted to a Girls hostel!
    if hostel and hostel.gender_type != target_hostel_type:
        logger.warning(
            f"Blocked cross-gender allotment: {mem_gender} member '{m.get('name')}' cannot be allotted to {hostel.name} ({hostel.gender_type})"
        )
        hostel = None
        room = None
        status = "Pending"
        remarks = f"Waiting for ready rooms in a {target_hostel_type} hostel"

    return {
        "team_name": t_name,
        "team_lead_name": group["team_lead_name"],
        "team_lead_email": group["team_lead_email"],
        "category": group["category"],
        "arrival_date": group["arrival_date"],
        "arrival_time": group["arrival_time"],
        "arrival_datetime": group["arrival_datetime"],
        "member_name": m["name"],
        "member_email": (m.get("email") or "").lower().strip(),
        "member_gender": mem_gender,
        "member_contact": m.get("contact", ""),
        "esummit_id": m.get("esummit_id", ""),
        "hostel": hostel,
        "room": room,
        "hostel_name": hostel.name if hostel else "",
        "room_number": room.room_number if room else "",
        "status": status,
        "remarks": remarks,
    }


def sync_all_room_allotted_counts():
    """
    Ultra-fast batch synchronization of Room.allotted_count across all rooms
    using a single SQL Count aggregation + bulk_update.
    Eliminates thousands of individual SQL count queries.
    """
    from django.db.models import Count
    # A bed is occupied whether the member is "Allotted" (room picked, not yet
    # arrived) OR "Checked In" (arrived and verified at the desk). Counting only
    # "Allotted" made checked-in beds look empty again, so later teams were
    # dropped into rooms that were already occupied — the double-booking bug.
    room_counts = dict(
        RoomAllotmentMember.objects.filter(
            status__in=["Allotted", "Checked In"], room__isnull=False
        )
        .values("room_id")
        .annotate(c=Count("id"))
        .values_list("room_id", "c")
    )

    rooms_to_update = []
    for r in Room.objects.all():
        actual_cnt = room_counts.get(r.id, 0)
        if r.allotted_count != actual_cnt:
            r.allotted_count = actual_cnt
            rooms_to_update.append(r)

    if rooms_to_update:
        Room.objects.bulk_update(rooms_to_update, ["allotted_count"], batch_size=1000)

    return room_counts


# A fixed key identifying the single global "room allotment" advisory lock.
_ALLOTMENT_LOCK_KEY = 782026


import contextlib


@contextlib.contextmanager
def _allotment_lock():
    """
    Serializes all room-allotment runs against each other using a PostgreSQL
    session-level advisory lock. Without this, two team form submissions (or a
    form submit and an admin re-run) could execute at the same time, BOTH read the
    same free beds, and BOTH assign them — double-booking a room. The lock makes
    each run wait its turn, so every run reads bed occupancy that already includes
    the previous run's writes. The lock auto-releases if the connection drops, and
    is skipped on non-PostgreSQL databases (e.g. a sqlite test DB).
    """
    from django.db import connection

    acquired = False
    if getattr(connection, "vendor", "") == "postgresql":
        try:
            with connection.cursor() as cur:
                cur.execute("SELECT pg_advisory_lock(%s)", [_ALLOTMENT_LOCK_KEY])
            acquired = True
        except Exception as e:
            logger.warning(f"Could not acquire allotment advisory lock (continuing without it): {e}")
    try:
        yield
    finally:
        if acquired:
            try:
                with connection.cursor() as cur:
                    cur.execute("SELECT pg_advisory_unlock(%s)", [_ALLOTMENT_LOCK_KEY])
            except Exception:
                pass


def run_room_auto_allotment(target_team_name=None, force=False):
    """
    Public entry point. Takes the global allotment lock so runs never overlap,
    then delegates to the core engine below.
    """
    with _allotment_lock():
        return _run_room_auto_allotment_core(target_team_name=target_team_name, force=force)


def _run_room_auto_allotment_core(target_team_name=None, force=False):
    """
    Core Room Allotment Engine:
    ===========================
    1. Sorts all arriving teams in increasing order of arrival time (earliest arrivals first).
    2. Separates members by gender:
       - Boys strictly allotted into Boys hostels of team's category.
       - Girls strictly allotted into Girls hostels of team's category.
    3. Single Team Allotment Model (team_name is primary key):
       - Exactly ONE record per team in RoomAllotment.
       - All members of the team are contained inside that one team record (both as structured JSON
         in members_allotment_data and relationally in RoomAllotmentMember).
    4. Neighbouring Room Allotment & Vacancy Matching:
       - For a team (e.g. size 3 in rooms of capacity 2):
         * Room 1 fills with 2 members.
         * The neighbouring room in natural sequence fills with the remaining 1 member.
       - Teammates spanning multiple rooms are always allotted into neighbouring rooms of the same hostel.
    5. High-Throughput Bulk Operations:
       - Uses bulk_create in batches of 1,000 for RoomAllotment and RoomAllotmentMember.
       - Aggregates room capacity counts in a single SQL query, scaling easily to 5,000+ people.
    """
    # Teams that have already checked in are LOCKED. Their rooms are final and must
    # never be reassigned or wiped by any (re-)allotment run, and their beds always
    # count as occupied. Check-in happens for the whole team at once, so the lock is
    # applied at team level.
    if target_team_name:
        _t = target_team_name.strip()
        if RoomAllotment.objects.filter(team_name__iexact=_t, status="Checked In").exists():
            # The targeted team is locked — nothing to (re-)allot.
            return {
                "success": True,
                "teams_processed": 0,
                "total_allotted": 0,
                "total_pending": 0,
                "locked": True,
            }

    frozen_team_keys = set(
        (name or "").lower().strip()
        for name in RoomAllotment.objects.filter(status="Checked In").values_list("team_name", flat=True)
    )

    # 1. Fetch arriving records
    qs = ArrivingDetails.objects.all()
    if target_team_name:
        qs = qs.filter(team_name__iexact=target_team_name.strip())

    teams_data = []
    max_future_dt = timezone.make_aware(datetime(2099, 12, 31, 23, 59, 59))

    for ad in qs:
        dt = parse_arrival_datetime(ad.arrival_date, ad.arrival_time)
        sort_key = dt if dt else max_future_dt
        teams_data.append({
            "arriving": ad,
            "parsed_dt": dt,
            "sort_key": sort_key,
        })

    # Sort increasing order of arrival datetime (earliest arrivals prioritized first)
    teams_data.sort(key=lambda x: (x["sort_key"], x["arriving"].created_at))

    # Members an admin placed by hand are kept by every run, forced or not.
    # Snapshot them before a forced run deletes and rebuilds the allotment rows.
    manual_qs = (
        RoomAllotmentMember.objects.filter(is_manual=True, status="Allotted", room__isnull=False)
        .exclude(allotment__status="Checked In")
        .select_related("hostel", "room", "allotment")
    )
    if target_team_name:
        manual_qs = manual_qs.filter(allotment__team_name__iexact=target_team_name.strip())
    manual_snapshot = list(manual_qs)

    # Wrap delete + re-sync in a transaction to prevent data loss on crash
    from django.db import transaction
    with transaction.atomic():
        if force:
            # Clear existing allotments to re-cluster from scratch — but NEVER touch
            # a team that has already checked in (their rooms are locked).
            if target_team_name:
                clean_target = target_team_name.strip()
                RoomAllotmentMember.objects.filter(
                    allotment__team_name__iexact=clean_target
                ).exclude(allotment__status="Checked In").delete()
                RoomAllotment.objects.filter(
                    team_name__iexact=clean_target
                ).exclude(status="Checked In").delete()
            else:
                RoomAllotmentMember.objects.exclude(allotment__status="Checked In").delete()
                RoomAllotment.objects.exclude(status="Checked In").delete()

        # Re-sync actual allotted_count from database for all rooms via fast batch query
        initial_room_counts = sync_all_room_allotted_counts()

        # A forced run deleted the manual rows above, so their beds must be added
        # back as occupied, or other teams could be placed on top of them.
        if force:
            for ram in manual_snapshot:
                initial_room_counts[ram.room_id] = initial_room_counts.get(ram.room_id, 0) + 1

    total_allotted = 0
    total_pending = 0
    processed_teams = len(teams_data)

    # Accumulate all member allotment results grouped by team_name
    team_member_results = {item["arriving"].team_name.strip(): [] for item in teams_data}

    # Pre-fetch all existing allotted members in memory to eliminate O(n^2) database queries per member
    from collections import defaultdict
    existing_allotted_by_team = defaultdict(list)
    if not force:
        for ram in RoomAllotmentMember.objects.filter(status="Allotted").select_related("hostel", "room", "allotment"):
            if ram.allotment:
                existing_allotted_by_team[ram.allotment.team_name.lower().strip()].append(ram)
    else:
        for ram in manual_snapshot:
            if ram.allotment:
                existing_allotted_by_team[ram.allotment.team_name.lower().strip()].append(ram)

    # Categories to process
    categories = ["Students", "School Students", "Startups"]
    # Include any custom categories from arriving details
    for item in teams_data:
        c = (item["arriving"].team_type or "").strip()
        if c and c not in categories:
            categories.append(c)

    genders = ["Male", "Female"]

    # Process each (category, gender) partition independently
    for category in categories:
        for gender in genders:
            target_hostel_gender = "Boys" if gender == "Male" else "Girls"

            # 1. Gather all team gender-groups in arrival order
            groups = []
            for item in teams_data:
                ad = item["arriving"]
                # Locked (checked-in) teams are never re-allotted; their beds are
                # already counted as occupied above, so other teams can't take them.
                if (ad.team_name or "").strip().lower() in frozen_team_keys:
                    continue
                dt = item["parsed_dt"]
                team_cat = (ad.team_type or "Students").strip()
                if team_cat.lower() != category.lower():
                    continue

                # Extract all members authoritatively from ArrivingDetails
                member_dicts = get_members_from_arriving_details(ad)

                # Filter members matching this gender
                gender_members = [m for m in member_dicts if m["gender"] == gender]
                if not gender_members:
                    continue

                # Filter out members that are already allotted (if not force) via instant in-memory lookup
                team_existing_rams = existing_allotted_by_team.get(ad.team_name.lower().strip(), [])
                unallotted_list = []
                already_matched_alt_ids = set()
                kept_hostel_ids = set()
                for m in gender_members:
                    existing = None
                    m_email = (m.get("email") or "").lower().strip()
                    m_esummit = (m.get("esummit_id") or "").lower().strip()
                    m_contact = (m.get("contact") or "").strip()
                    m_name = (m.get("name") or "").lower().strip()

                    for cand in team_existing_rams:
                        if cand.id in already_matched_alt_ids:
                            continue
                        if m_email and cand.member_email and cand.member_email.lower().strip() == m_email:
                            existing = cand
                            break
                        if not existing and m_esummit and cand.esummit_id and cand.esummit_id.lower().strip() == m_esummit:
                            existing = cand
                            break
                        if not existing and m_contact and cand.member_contact and cand.member_contact.strip() == m_contact:
                            existing = cand
                            break
                        if not existing and m_name and cand.member_name and cand.member_name.lower().strip() == m_name:
                            existing = cand
                            break

                    # Existing allotment is ONLY valid if:
                    # 1. Not force re-allotment
                    # 2. Room is ready
                    # 3. Hostel gender_type matches target_hostel_gender (Girls for female, Boys for male)
                    if existing and (not force or existing.is_manual):
                        is_valid_hostel = (
                            existing.hostel
                            and existing.hostel.gender_type == target_hostel_gender
                            and existing.room
                            and existing.room.status == "Ready"
                        )
                        if is_valid_hostel:
                            already_matched_alt_ids.add(existing.id)
                            kept_hostel_ids.add(existing.hostel.id)
                            total_allotted += 1
                            team_member_results[ad.team_name.strip()].append({
                                "team_name": ad.team_name.strip(),
                                "team_lead_name": ad.team_lead_name,
                                "team_lead_email": ad.team_lead_email,
                                "category": team_cat,
                                "arrival_date": ad.arrival_date,
                                "arrival_time": ad.arrival_time,
                                "arrival_datetime": dt,
                                "member_name": existing.member_name,
                                "member_email": existing.member_email,
                                "member_gender": existing.member_gender,
                                "member_contact": existing.member_contact,
                                "esummit_id": existing.esummit_id,
                                "hostel": existing.hostel,
                                "room": existing.room,
                                "hostel_name": existing.hostel_name,
                                "room_number": existing.room_number,
                                "status": "Allotted",
                                "remarks": existing.remarks,
                                "is_manual": bool(existing.is_manual),
                            })
                            continue
                        else:
                            # On a forced run the row is already gone; only a normal
                            # run still has a stale row to remove.
                            if not force:
                                existing.delete()
                            existing = None

                    unallotted_list.append(m)

                if unallotted_list:
                    groups.append({
                        "ad": ad,
                        "team_name": ad.team_name.strip(),
                        "team_lead_name": ad.team_lead_name or "",
                        "team_lead_email": ad.team_lead_email or "",
                        "category": team_cat,
                        "arrival_date": ad.arrival_date or "",
                        "arrival_time": ad.arrival_time or "",
                        "arrival_datetime": dt,
                        "sort_key": item["sort_key"],
                        "all_members": gender_members,
                        "unallotted_members": unallotted_list,
                        "allotted": False,
                        # Teammates already kept in a hostel pin the rest of this
                        # gender group to that same hostel (one hostel per gender).
                        "required_hostel_id": next(iter(kept_hostel_ids)) if kept_hostel_ids else None,
                    })

            if not groups:
                continue

            # 2. Find eligible hostels matching this category and exact gender
            hostels = list(Hostel.objects.filter(
                hostel_for__iexact=category,
                gender_type=target_hostel_gender
            ).order_by("name"))

            # Fallback to any hostel of that gender if no category-specific hostel exists
            if not hostels:
                hostels = list(Hostel.objects.filter(
                    gender_type=target_hostel_gender
                ).order_by("name"))

            # 3. Collect ready rooms grouped by hostel
            # STRICT RESTRICTION:
            # All boys of a particular team must be allotted into the SAME hostel.
            # All girls of a particular team must be allotted into the SAME hostel.
            # Teammates must NEVER be split across multiple hostels.
            hostel_data = []
            for h in hostels:
                h_rooms = list(h.rooms.filter(status="Ready"))
                h_rooms.sort(key=room_sort_key)
                room_entries = []
                for r in h_rooms:
                    cap = max(1, r.capacity)
                    used = initial_room_counts.get(r.id, 0)
                    room_entries.append({
                        "model": r,
                        "hostel": h,
                        "capacity": cap,
                        "allotted_count": used,
                        "remaining_capacity": max(0, cap - used),
                    })
                total_avail = sum(r["remaining_capacity"] for r in room_entries)
                if total_avail > 0:
                    hostel_data.append({
                        "hostel": h,
                        "rooms": room_entries,
                        "available_capacity": total_avail,
                    })

            # 4. Core Allotment Loop: Hostel-Isolated Sequential Allotment
            for hd in hostel_data:
                h_model = hd["hostel"]
                rooms = hd["rooms"]
                room_idx = 0

                while room_idx < len(rooms) and hd["available_capacity"] > 0:
                    if rooms[room_idx]["remaining_capacity"] <= 0:
                        room_idx += 1
                        continue

                    cur_room = rooms[room_idx]
                    rem = cur_room["remaining_capacity"]
                    cap = cur_room["capacity"]

                    chosen_group = None

                    # Vacancy matching if partially filled room
                    if 0 < rem < cap:
                        for g in groups:
                            if not g["allotted"] and g.get("required_hostel_id") in (None, h_model.id) and len(g["unallotted_members"]) == rem:
                                if len(g["unallotted_members"]) <= hd["available_capacity"]:
                                    chosen_group = g
                                    break

                        if not chosen_group:
                            for g in groups:
                                if not g["allotted"] and g.get("required_hostel_id") in (None, h_model.id) and len(g["unallotted_members"]) == rem + 1:
                                    if len(g["unallotted_members"]) <= hd["available_capacity"]:
                                        chosen_group = g
                                        break

                        if not chosen_group:
                            for g in groups:
                                if not g["allotted"] and g.get("required_hostel_id") in (None, h_model.id) and 0 < len(g["unallotted_members"]) <= hd["available_capacity"]:
                                    chosen_group = g
                                    break
                    else:
                        for g in groups:
                            if not g["allotted"] and g.get("required_hostel_id") in (None, h_model.id) and 0 < len(g["unallotted_members"]) <= hd["available_capacity"]:
                                chosen_group = g
                                break

                    if not chosen_group:
                        break

                    members_to_allot = list(chosen_group["unallotted_members"])
                    m_idx = 0

                    while m_idx < len(members_to_allot) and room_idx < len(rooms):
                        target_room_entry = rooms[room_idx]
                        if target_room_entry["remaining_capacity"] <= 0:
                            room_idx += 1
                            continue

                        space = target_room_entry["remaining_capacity"]
                        members_chunk = members_to_allot[m_idx : m_idx + space]

                        for m in members_chunk:
                            is_spill = (target_room_entry["model"].id != cur_room["model"].id)
                            remarks = (
                                f"Allotted in neighbouring Room {target_room_entry['model'].room_number} ({h_model.name})"
                                if is_spill
                                else f"Allotted in {h_model.name} ({h_model.gender_type}) Room {target_room_entry['model'].room_number}"
                            )
                            alt_dict = save_member_allotment(
                                chosen_group,
                                m,
                                hostel=h_model,
                                room=target_room_entry["model"],
                                status="Allotted",
                                remarks=remarks,
                            )
                            team_member_results[chosen_group["team_name"].strip()].append(alt_dict)
                            target_room_entry["allotted_count"] += 1
                            target_room_entry["remaining_capacity"] -= 1
                            hd["available_capacity"] -= 1
                            total_allotted += 1

                        m_idx += len(members_chunk)
                        if target_room_entry["remaining_capacity"] <= 0:
                            room_idx += 1

                    chosen_group["unallotted_members"] = []
                    chosen_group["allotted"] = True

            # 5. Handle any remaining unallotted members when ready rooms cannot fit whole team in a single hostel
            for g in groups:
                if len(g["unallotted_members"]) > 0:
                    needed = len(g["unallotted_members"])
                    missing_reason = (
                        f"Waiting for ready rooms in a single {target_hostel_gender} hostel ({category}) to accommodate all {needed} members together"
                        if hostels
                        else f"No {target_hostel_gender} hostel found configured for category '{category}'"
                    )
                    for m in g["unallotted_members"]:
                        alt_dict = save_member_allotment(
                            g,
                            m,
                            hostel=None,
                            room=None,
                            status="Pending",
                            remarks=missing_reason,
                        )
                        team_member_results[g["team_name"].strip()].append(alt_dict)
                        total_pending += 1
                    g["unallotted_members"] = []
                    g["allotted"] = True

    # 6. Database save: Exactly ONE RoomAllotment record per team (team_name is primary key)
    # High-throughput batch creation with bulk_create for 5,000+ member scale
    ad_by_name = {item["arriving"].team_name.strip(): item["arriving"] for item in teams_data}

    allotment_objs = []
    member_objs = []

    for t_name, members_res in team_member_results.items():
        if not members_res:
            continue
        ad = ad_by_name.get(t_name)
        allotted_count = sum(1 for x in members_res if x["status"] == "Allotted")
        pending_count = len(members_res) - allotted_count
        if allotted_count == len(members_res) and len(members_res) > 0:
            overall_status = "Allotted"
        elif allotted_count > 0:
            overall_status = "Partially Allotted"
        else:
            overall_status = "Pending"

        summary_str = build_rooms_summary(members_res)

        json_members = [
            {
                "name": x["member_name"],
                "email": x["member_email"],
                "gender": x["member_gender"],
                "contact": x["member_contact"],
                "esummit_id": x["esummit_id"],
                "hostel_id": x["hostel"].id if x.get("hostel") else None,
                "hostel_name": x["hostel_name"],
                "room_id": x["room"].id if x.get("room") else None,
                "room_number": x["room_number"],
                "status": x["status"],
                "remarks": x["remarks"],
                "manual": bool(x.get("is_manual")),
            }
            for x in members_res
        ]

        arr_dt = parse_arrival_datetime(ad.arrival_date, ad.arrival_time) if ad else members_res[0].get("arrival_datetime")

        allotment_objs.append(
            RoomAllotment(
                team_name=t_name,
                team_lead_name=ad.team_lead_name if ad else (members_res[0]["team_lead_name"] if members_res else ""),
                team_lead_email=ad.team_lead_email if ad else (members_res[0]["team_lead_email"] if members_res else ""),
                category=ad.team_type if ad else (members_res[0]["category"] if members_res else "Students"),
                arrival_date=ad.arrival_date if ad else (members_res[0]["arrival_date"] if members_res else ""),
                arrival_time=ad.arrival_time if ad else (members_res[0]["arrival_time"] if members_res else ""),
                arrival_datetime=arr_dt,
                total_members=len(members_res),
                total_allotted=allotted_count,
                total_pending=pending_count,
                allotted_summary=summary_str,
                status=overall_status,
                members_allotment_data=json_members,
            )
        )

        for x in members_res:
            member_objs.append(
                RoomAllotmentMember(
                    allotment_id=t_name,
                    member_name=x["member_name"],
                    member_email=x["member_email"],
                    member_gender=x["member_gender"],
                    member_contact=x["member_contact"],
                    esummit_id=x["esummit_id"],
                    hostel=x.get("hostel"),
                    room=x.get("room"),
                    hostel_name=x["hostel_name"],
                    room_number=x["room_number"],
                    status=x["status"],
                    remarks=x["remarks"],
                    is_manual=bool(x.get("is_manual")),
                )
            )

    # Delete-then-recreate MUST be a single atomic transaction. Previously the
    # delete happened before (and outside) the insert transaction, so a crash or
    # timeout in between wiped every allotment and left the tables empty — and the
    # next page load then saw "missing" teams and kicked off another full run.
    # Keeping both in one transaction means a failure rolls back to the old data.
    with transaction.atomic():
        # Re-create fresh allotments — but keep locked (checked-in) teams untouched.
        if target_team_name:
            clean_target = target_team_name.strip()
            RoomAllotmentMember.objects.filter(
                allotment__team_name__iexact=clean_target
            ).exclude(allotment__status="Checked In").delete()
            RoomAllotment.objects.filter(
                team_name__iexact=clean_target
            ).exclude(status="Checked In").delete()
        else:
            RoomAllotmentMember.objects.exclude(allotment__status="Checked In").delete()
            RoomAllotment.objects.exclude(status="Checked In").delete()

        if allotment_objs:
            RoomAllotment.objects.bulk_create(allotment_objs, batch_size=1000)

        if member_objs:
            RoomAllotmentMember.objects.bulk_create(member_objs, batch_size=1000)

        # Sync room allotted counts in a single batch query
        sync_all_room_allotted_counts()

    return {
        "success": True,
        "teams_processed": processed_teams,
        "total_allotted": total_allotted,
        "total_pending": total_pending,
    }


def get_team_allotments_grouped():
    """
    Returns all teams with their members and room allotments,
    strictly sorted in ascending order of arrival time (earliest arrivals first).
    Source of truth for all members is ArrivingDetails.
    Pre-fetches all RoomAllotment in memory for instant O(1) lookups at scale.
    """
    # 1. Pre-fetch existing allotments into memory for instant O(1) matching
    allots_map = {a.team_name.lower().strip(): a for a in RoomAllotment.objects.all()}
    all_ad_list = list(ArrivingDetails.objects.all().prefetch_related("members"))

    # Healing check: If any arriving team has:
    #    - no RoomAllotment record
    #    - fewer allotted members than ArrivingDetails members
    #    - boys split across multiple hostels
    #    - girls split across multiple hostels
    #    - any female allotted into a Boys hostel
    #    - any male allotted into a Girls hostel
    # Re-allot fresh!
    teams_needing_reallot = []
    for ad_chk in all_ad_list:
        chk_members = get_members_from_arriving_details(ad_chk)
        t_name = ad_chk.team_name.strip()
        team_alt = allots_map.get(t_name.lower())

        # Locked: a team that has checked in must never be re-allotted, whatever
        # the heal-check would otherwise conclude. Their rooms are final.
        if team_alt and team_alt.status == "Checked In":
            continue

        needs_reallot = False

        if not team_alt:
            needs_reallot = True
        elif team_alt.total_members < len(chk_members):
            needs_reallot = True
        else:
            m_list = team_alt.members_allotment_data or []
            boy_hostels = set(x.get("hostel_name") for x in m_list if x.get("gender") == "Male" and x.get("status") == "Allotted")
            girl_hostels = set(x.get("hostel_name") for x in m_list if x.get("gender") == "Female" and x.get("status") == "Allotted")
            if len(boy_hostels) > 1 or len(girl_hostels) > 1:
                needs_reallot = True
            if not needs_reallot:
                for x in m_list:
                    if x.get("status") == "Allotted" and x.get("hostel_id"):
                        try:
                            h = Hostel.objects.filter(id=x["hostel_id"]).first()
                            if h:
                                if x.get("gender") == "Female" and h.gender_type != "Girls":
                                    needs_reallot = True
                                    break
                                if x.get("gender") == "Male" and h.gender_type != "Boys":
                                    needs_reallot = True
                                    break
                        except Exception:
                            pass

        if needs_reallot:
            teams_needing_reallot.append(t_name)

    if teams_needing_reallot:
        if len(teams_needing_reallot) >= 5 or len(teams_needing_reallot) == len(all_ad_list):
            try:
                run_room_auto_allotment(force=True)
            except Exception as e:
                logger.warning(f"Full auto-allotment failed: {e}")
        else:
            for t_name in teams_needing_reallot:
                try:
                    run_room_auto_allotment(target_team_name=t_name, force=True)
                except Exception as e:
                    logger.warning(f"Auto-allot for team {t_name} failed: {e}")

        # Refresh map after re-allotment
        allots_map = {a.team_name.lower().strip(): a for a in RoomAllotment.objects.all()}

    # Query all ArrivingDetails to preserve the arrival sort order
    max_future_dt = timezone.make_aware(datetime(2099, 12, 31, 23, 59, 59))

    annotated = []
    for ad in all_ad_list:
        dt = parse_arrival_datetime(ad.arrival_date, ad.arrival_time)
        sort_key = dt if dt else max_future_dt
        annotated.append({"ad": ad, "dt": dt, "sort_key": sort_key})

    # Sort increasing order of arrival datetime
    annotated.sort(key=lambda x: (x["sort_key"], x["ad"].created_at))

    grouped_teams = []
    total_members_count = 0
    total_allotted_count = 0
    total_pending_count = 0

    for idx, item in enumerate(annotated, start=1):
        ad = item["ad"]
        dt = item["dt"]
        t_name = ad.team_name.strip()

        # 1. Authoritative members directly from ArrivingDetails
        all_members = get_members_from_arriving_details(ad)

        # 2. Existing single allotment record for this team (O(1) memory lookup)
        team_alt = allots_map.get(t_name.lower())
        alt_members_list = list(team_alt.members_allotment_data) if (team_alt and team_alt.members_allotment_data) else []

        members_data = []
        used_indices = set()

        # Match each member in ArrivingDetails with their allotment data
        for s_idx, m in enumerate(all_members, start=1):
            m_gender = m["gender"]
            expected_hostel_gender = "Girls" if m_gender == "Female" else "Boys"
            matched_dict = None

            # 1. Match by email
            for i, x in enumerate(alt_members_list):
                if i in used_indices:
                    continue
                if m.get("email") and x.get("email") and m["email"].lower().strip() == x["email"].lower().strip():
                    matched_dict = x
                    used_indices.add(i)
                    break

            # 2. Match by esummit_id
            if not matched_dict:
                for i, x in enumerate(alt_members_list):
                    if i in used_indices:
                        continue
                    if m.get("esummit_id") and x.get("esummit_id") and m["esummit_id"].lower().strip() == x["esummit_id"].lower().strip():
                        matched_dict = x
                        used_indices.add(i)
                        break

            # 3. Match by contact
            if not matched_dict:
                for i, x in enumerate(alt_members_list):
                    if i in used_indices:
                        continue
                    if m.get("contact") and x.get("contact") and m["contact"] == x["contact"]:
                        matched_dict = x
                        used_indices.add(i)
                        break

            # 4. Match by name
            if not matched_dict:
                for i, x in enumerate(alt_members_list):
                    if i in used_indices:
                        continue
                    if m.get("name") and x.get("name") and m["name"].lower().strip() == x["name"].lower().strip():
                        matched_dict = x
                        used_indices.add(i)
                        break

            # 5. Match by gender fallback
            if not matched_dict:
                for i, x in enumerate(alt_members_list):
                    if i in used_indices:
                        continue
                    if x.get("gender") == m_gender:
                        matched_dict = x
                        used_indices.add(i)
                        break

            if matched_dict:
                h_name = matched_dict.get("hostel_name", "")
                r_num = matched_dict.get("room_number", "")
                m_status = matched_dict.get("status", "Pending")
                remarks = matched_dict.get("remarks", "")
                is_manual = bool(matched_dict.get("manual"))
            else:
                is_manual = False
                h_name = ""
                r_num = ""
                m_status = "Pending"
                remarks = f"Waiting for ready rooms in a {expected_hostel_gender} hostel"

            members_data.append({
                "id": s_idx,
                "member_name": m["name"],
                "member_email": m["email"],
                "member_gender": m_gender,
                "member_contact": m["contact"],
                "esummit_id": m["esummit_id"],
                "hostel_name": h_name,
                "room_number": r_num,
                "status": m_status,
                "remarks": remarks,
                "is_manual": is_manual,
            })

            if m_status == "Allotted":
                total_allotted_count += 1
            else:
                total_pending_count += 1
            total_members_count += 1

        team_allotted = sum(1 for m in members_data if m["status"] == "Allotted")
        team_pending = len(members_data) - team_allotted
        if team_allotted == len(members_data) and len(members_data) > 0:
            team_status = "Allotted"
        elif team_allotted > 0:
            team_status = "Partially Allotted"
        else:
            team_status = "Pending"

        grouped_teams.append({
            "order": idx,
            "team_name": t_name,
            "team_lead_name": ad.team_lead_name,
            "team_lead_email": ad.team_lead_email,
            "category": ad.team_type or "Students",
            "arrival_date": ad.arrival_date,
            "arrival_time": ad.arrival_time,
            "arrival_iso": dt.isoformat() if dt else "",
            "total_members": len(members_data),
            "status": team_status,
            "locked": bool(team_alt and team_alt.status == "Checked In"),
            "members": members_data,
        })

    return {
        "success": True,
        "total_teams": len(grouped_teams),
        "total_members": total_members_count,
        "total_allotted": total_allotted_count,
        "total_pending": total_pending_count,
        "teams": grouped_teams,
    }


# ==============================================================================
# MANUAL ROOM CHANGE (ADMIN)
# ==============================================================================

class ManualAllotmentError(Exception):
    """A manual room change that breaks an allotment rule. The message is shown to the admin."""

    def __init__(self, message, code="INVALID_ALLOTMENT"):
        super().__init__(message)
        self.message = message
        self.code = code


def _match_allotment_member(rows, ref):
    """
    Finds the RoomAllotmentMember row the admin clicked on. Narrows the team's rows
    by each identifying field the frontend sent (email, E-Summit ID, contact, name,
    gender, current hostel/room), so duplicate names or emails still resolve to the
    right row whenever any field tells them apart.
    """
    def low(v):
        return str(v or "").lower().strip()

    criteria = [
        (low(ref.get("member_email")), lambda r: low(r.member_email)),
        (low(ref.get("esummit_id")), lambda r: low(r.esummit_id)),
        (str(ref.get("member_contact") or "").strip(), lambda r: str(r.member_contact or "").strip()),
        (low(ref.get("member_name")), lambda r: low(r.member_name)),
        (normalize_gender(ref.get("member_gender")) if ref.get("member_gender") else "",
         lambda r: normalize_gender(r.member_gender)),
        (low(ref.get("hostel_name")), lambda r: low(r.hostel_name)),
        (low(ref.get("room_number")), lambda r: low(r.room_number)),
    ]

    candidates = list(rows)
    matched_any = False
    for value, getter in criteria:
        if not value:
            continue
        narrowed = [r for r in candidates if getter(r) == value]
        if narrowed:
            candidates = narrowed
            matched_any = True
    return candidates[0] if (matched_any and candidates) else None


def _refresh_team_allotment_record(team_alt, rows):
    """Rebuilds the team's JSON copy, counts, status and summary from its member rows."""
    json_members = [
        {
            "name": r.member_name,
            "email": r.member_email,
            "gender": r.member_gender,
            "contact": r.member_contact,
            "esummit_id": r.esummit_id,
            "hostel_id": r.hostel_id,
            "hostel_name": r.hostel_name,
            "room_id": r.room_id,
            "room_number": r.room_number,
            "status": r.status,
            "remarks": r.remarks,
            "manual": bool(r.is_manual),
        }
        for r in rows
    ]
    allotted = sum(1 for r in rows if r.status == "Allotted")
    if rows and allotted == len(rows):
        team_status = "Allotted"
    elif allotted > 0:
        team_status = "Partially Allotted"
    else:
        team_status = "Pending"

    team_alt.members_allotment_data = json_members
    team_alt.total_members = len(rows)
    team_alt.total_allotted = allotted
    team_alt.total_pending = len(rows) - allotted
    team_alt.status = team_status
    team_alt.allotted_summary = build_rooms_summary(json_members)
    team_alt.save(update_fields=[
        "members_allotment_data", "total_members", "total_allotted",
        "total_pending", "status", "allotted_summary", "updated_at",
    ])


def manual_assign_member(team_name, member_ref, room_id, move_group=False):
    """
    Moves one team member (or, with move_group, every teammate of the same gender)
    into a room chosen by an admin, enforcing the same rules as auto-allotment:

      1. Checked-in teams are locked.
      2. Gender: males only in Boys hostels, females only in Girls hostels.
      3. Category: the hostel must be for the team's category (Students / School
         Students / Startups). As in auto-allotment, if no hostel of that category
         exists for this gender, any hostel of the right gender is accepted.
      4. The room must be marked Ready.
      5. Capacity: beds taken (Allotted + Checked In) may not exceed room capacity.
      6. One hostel per gender per team: a single member can't be moved away from
         the hostel their same-gender teammates are in. Moving the whole gender group
         together (move_group) fills the chosen room first, then the next Ready rooms
         of that hostel in room-number order.

    Moved members are flagged is_manual, so later auto-allotment runs keep them.
    Returns a list of {"name", "hostel", "room"} for the members moved.
    """
    from django.db import transaction
    from django.db.models import Count

    if not team_name or not str(team_name).strip():
        raise ManualAllotmentError("Team name is required.", "BAD_REQUEST")
    try:
        room_id = int(room_id)
    except (TypeError, ValueError):
        raise ManualAllotmentError("Please choose a room.", "BAD_REQUEST")

    with _allotment_lock():
        with transaction.atomic():
            team_alt = (
                RoomAllotment.objects.select_for_update()
                .filter(team_name__iexact=str(team_name).strip())
                .first()
            )
            if not team_alt:
                raise ManualAllotmentError(
                    "This team has no allotment record yet. Run Auto-Allot Rooms first, then change rooms.",
                    "NO_ALLOTMENT",
                )
            if team_alt.status == "Checked In":
                raise ManualAllotmentError(
                    f"{team_alt.team_name} has already checked in, so its rooms are locked.",
                    "TEAM_LOCKED",
                )

            rows = list(team_alt.members.select_related("hostel", "room").order_by("id"))
            member = _match_allotment_member(rows, member_ref or {})
            if not member:
                raise ManualAllotmentError(
                    "Could not find this member in the team's allotment record. Refresh the page and try again.",
                    "MEMBER_NOT_FOUND",
                )

            room = Room.objects.select_for_update().select_related("hostel").filter(id=room_id).first()
            if not room:
                raise ManualAllotmentError("The selected room no longer exists.", "ROOM_NOT_FOUND")
            hostel = room.hostel

            gender = normalize_gender(member.member_gender)
            needed_type = "Girls" if gender == "Female" else "Boys"
            group_word = "girls" if gender == "Female" else "boys"

            # Rule 2: gender
            if hostel.gender_type != needed_type:
                raise ManualAllotmentError(
                    f"{member.member_name} is {gender}, but {hostel.name} is a {hostel.gender_type} hostel. "
                    f"{gender} members can only be placed in {needed_type} hostels.",
                    "GENDER_MISMATCH",
                )

            # Rule 3: category
            category = (team_alt.category or "Students").strip()
            category_hostels_exist = Hostel.objects.filter(
                hostel_for__iexact=category, gender_type=needed_type
            ).exists()
            if category_hostels_exist and (hostel.hostel_for or "").strip().lower() != category.lower():
                raise ManualAllotmentError(
                    f"{team_alt.team_name} is a '{category}' team, but {hostel.name} is for '{hostel.hostel_for}'. "
                    f"Choose a {needed_type} hostel for {category}.",
                    "CATEGORY_MISMATCH",
                )

            # Rule 4: readiness
            if room.status != "Ready":
                raise ManualAllotmentError(
                    f"Room {room.room_number} in {hostel.name} is marked Not Ready. Mark it Ready first.",
                    "ROOM_NOT_READY",
                )

            same_gender = [r for r in rows if normalize_gender(r.member_gender) == gender]

            if move_group:
                movers = same_gender
            else:
                movers = [member]
                # Rule 6: one hostel per gender per team
                others = [
                    r for r in same_gender
                    if r.id != member.id and r.status in ("Allotted", "Checked In") and r.hostel_id
                ]
                other_hostel_ids = {r.hostel_id for r in others}
                if other_hostel_ids and other_hostel_ids != {hostel.id}:
                    other_names = ", ".join(sorted({r.hostel_name or "another hostel" for r in others}))
                    raise ManualAllotmentError(
                        f"All {group_word} of a team must stay in one hostel. The other {group_word} of "
                        f"{team_alt.team_name} are in {other_names}. Pick a room there, or tick "
                        f"'Move all {group_word} of this team together' to move them all to {hostel.name}.",
                        "SPLIT_HOSTEL",
                    )

            if any(r.status == "Checked In" for r in movers):
                raise ManualAllotmentError(
                    "A member being moved has already checked in, so their room is locked.",
                    "MEMBER_LOCKED",
                )

            # Rule 5: capacity. Beds held by the people being moved don't count against them.
            mover_ids = [r.id for r in movers]
            occupancy = dict(
                RoomAllotmentMember.objects.filter(
                    status__in=["Allotted", "Checked In"], room__hostel=hostel
                )
                .exclude(id__in=mover_ids)
                .values("room_id")
                .annotate(c=Count("id"))
                .values_list("room_id", "c")
            )

            def free_beds(r):
                return max(1, r.capacity) - occupancy.get(r.id, 0)

            if free_beds(room) < 1:
                raise ManualAllotmentError(
                    f"Room {room.room_number} in {hostel.name} is full "
                    f"({occupancy.get(room.id, 0)}/{max(1, room.capacity)} beds taken).",
                    "ROOM_FULL",
                )

            # Chosen room first, then the following Ready rooms in natural order,
            # then the earlier ones (keeps teammates in neighbouring rooms).
            if len(movers) == 1:
                plan = [(movers[0], room)]
            else:
                ready_rooms = sorted(hostel.rooms.filter(status="Ready"), key=room_sort_key)
                idx = next((i for i, r in enumerate(ready_rooms) if r.id == room.id), 0)
                ordered = ready_rooms[idx:] + ready_rooms[:idx]
                total_free = sum(max(0, free_beds(r)) for r in ordered)
                if total_free < len(movers):
                    raise ManualAllotmentError(
                        f"Not enough free beds in {hostel.name} to move all {len(movers)} {group_word} of "
                        f"{team_alt.team_name} together: only {total_free} free in Ready rooms.",
                        "NOT_ENOUGH_BEDS",
                    )
                plan = []
                pending_movers = list(movers)
                for r in ordered:
                    for _ in range(max(0, free_beds(r))):
                        if not pending_movers:
                            break
                        plan.append((pending_movers.pop(0), r))
                    if not pending_movers:
                        break

            moved = []
            for mem, target in plan:
                mem.hostel = hostel
                mem.room = target
                mem.hostel_name = hostel.name
                mem.room_number = target.room_number
                mem.status = "Allotted"
                mem.is_manual = True
                mem.remarks = f"Manually allotted by admin to {hostel.name} Room {target.room_number}"
                mem.save(update_fields=[
                    "hostel", "room", "hostel_name", "room_number",
                    "status", "is_manual", "remarks", "updated_at",
                ])
                moved.append({"name": mem.member_name, "hostel": hostel.name, "room": target.room_number})

            _refresh_team_allotment_record(team_alt, rows)
            sync_all_room_allotted_counts()

    return moved
