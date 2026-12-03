from django.db import models
from django.contrib.auth.hashers import make_password, check_password, identify_hasher


class TeamLead(models.Model):
    ROLE_CHOICES = (
        ("Admin", "Admin"),
        ("Coordie", "Coordie"),
        ("Attendee", "Attendee"),
    )

    name = models.CharField(max_length=150, blank=True, default="")
    email = models.EmailField(unique=True, db_index=True)
    password = models.CharField(max_length=255)
    contact = models.CharField(max_length=20, blank=True, default="")
    role = models.CharField(
        max_length=20,
        choices=ROLE_CHOICES,
        default="Attendee",
        verbose_name="Role",
        help_text="Role of the user: Admin, Coordie, or Attendee",
    )
    filled_the_mandatory_form = models.BooleanField(
        default=False,
        verbose_name="Filled the mandatory form",
        help_text="Designates whether this team lead has submitted their arriving details mandatory form."
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Team Lead"
        verbose_name_plural = "Team Leads"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name or self.email} ({self.role})"

    def set_password(self, raw_password):
        self.password = make_password(raw_password)

    def check_password(self, raw_password):
        if not self.password or not raw_password:
            return False
        pw = str(raw_password)
        try:
            if check_password(pw, self.password) or check_password(pw.strip(), self.password):
                return True
        except Exception:
            pass
        # Never compare plaintext — only hashed passwords are accepted
        return False

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.email.lower().strip()
            # If arriving details exist for this email, automatically sync filled_the_mandatory_form
            try:
                if ArrivingDetails.objects.filter(team_lead_email__iexact=self.email).exists():
                    self.filled_the_mandatory_form = True
            except Exception:
                pass
        if self.password:
            try:
                identify_hasher(self.password)
            except (ValueError, TypeError):
                self.password = make_password(self.password)
        super().save(*args, **kwargs)


class ArrivingDetails(models.Model):
    team_name = models.CharField(max_length=255, primary_key=True, verbose_name="Team Name")
    team_lead_name = models.CharField(max_length=255)
    team_lead_email = models.EmailField(db_index=True)
    total_members = models.IntegerField(default=0)
    total_males = models.IntegerField(default=0)
    total_females = models.IntegerField(default=0)

    TEAM_TYPE_CHOICES = (
        ("Students", "Students"),
        ("School Students", "School Students"),
        ("Startups", "Startups"),
    )

    # Form response fields
    arrival_date = models.CharField(max_length=100, help_text="e.g. 10th December 2026")
    arrival_time = models.CharField(max_length=50, help_text="Expected time of arrival e.g. 14:30")
    team_type = models.CharField(
        max_length=50,
        choices=TEAM_TYPE_CHOICES,
        blank=True,
        default="",
        verbose_name="You / Team are",
        help_text="Category: Students, School Students, or Startups",
    )
    is_details_correct = models.CharField(max_length=10, default="Yes", help_text="Yes or No")
    wrong_details_explanation = models.TextField(
        blank=True, default="", help_text="Explanation if details are incorrect"
    )

    # Team members data stored as structured JSON
    members_data = models.JSONField(
        default=list,
        blank=True,
        verbose_name="Team Members",
        help_text="Detailed list of team members (name, email, gender, contact, esummit_id)"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Arriving Details"
        verbose_name_plural = "Arriving Details"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.team_name}"

    def sync_members_from_summit26(self, force=False):
        """
        Automatically fetches and synchronizes team members and counts
        from summit26.models.AccomodationTeam for this team.
        Never overwrites or deletes members if current members_data already contains them.
        """
        try:
            from summit26.models import AccomodationTeam

            team = None
            if self.team_name:
                team = AccomodationTeam.objects.filter(team_name__iexact=self.team_name.strip()).prefetch_related("members").first()
            if not team and self.team_lead_email:
                team = AccomodationTeam.objects.filter(team_lead_email__iexact=self.team_lead_email.strip()).prefetch_related("members").first()

            if team:
                changed = False
                if not self.team_lead_name and team.team_lead_name:
                    self.team_lead_name = team.team_lead_name
                    changed = True

                team_members = list(team.members.all())
                formatted_list = [
                    {
                        "name": m.name or "",
                        "email": (m.email or "").strip().lower(),
                        "gender": m.gender or "",
                        "contact": m.contact or "",
                        "esummit_id": m.esummit_id or "",
                    }
                    for m in team_members
                ]

                current_count = len(self.members_data) if isinstance(self.members_data, list) else 0

                # Only update total_members if empty or if summit26 has strictly more members
                if not self.total_members or (force and not current_count):
                    self.total_members = max(team.total_members, current_count)
                    self.total_males = team.total_males
                    self.total_females = team.total_females
                    changed = True

                # Never destroy members_data if it already has data unless summit26 has strictly more members
                if not self.members_data:
                    self.members_data = formatted_list
                    changed = True
                elif force and len(formatted_list) > current_count:
                    self.members_data = formatted_list
                    changed = True

                if changed and self.pk:
                    ArrivingDetails.objects.filter(pk=self.pk).update(
                        team_lead_name=self.team_lead_name,
                        total_members=self.total_members,
                        total_males=self.total_males,
                        total_females=self.total_females,
                        members_data=self.members_data,
                    )

                # Sync relational ArrivingTeamMember objects only if none exist
                if self.pk and self.members.count() == 0 and formatted_list:
                    for m in formatted_list:
                        ArrivingTeamMember.objects.create(
                            arriving_details=self,
                            name=m["name"],
                            email=m["email"],
                            gender=m["gender"],
                            contact=m["contact"],
                            esummit_id=m["esummit_id"],
                        )
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(f"Could not sync summit26 members for {self.team_name}: {e}")

    def save(self, *args, **kwargs):
        if self.team_name:
            self.team_name = self.team_name.strip()
        if self.team_lead_email:
            self.team_lead_email = self.team_lead_email.lower().strip()

        # Pre-populate members_data from summit26 AccomodationTeam if empty
        if not self.members_data and (self.team_name or self.team_lead_email):
            try:
                from summit26.models import AccomodationTeam
                team = None
                if self.team_name:
                    team = AccomodationTeam.objects.filter(team_name__iexact=self.team_name).prefetch_related("members").first()
                if not team and self.team_lead_email:
                    team = AccomodationTeam.objects.filter(team_lead_email__iexact=self.team_lead_email).prefetch_related("members").first()
                if team:
                    if not self.total_members:
                        self.total_members = team.total_members
                        self.total_males = team.total_males
                        self.total_females = team.total_females
                    if not self.team_lead_name and team.team_lead_name:
                        self.team_lead_name = team.team_lead_name
                    self.members_data = [
                        {
                            "name": m.name or "",
                            "email": (m.email or "").strip().lower(),
                            "gender": m.gender or "",
                            "contact": m.contact or "",
                            "esummit_id": m.esummit_id or "",
                        }
                        for m in team.members.all()
                    ]
            except Exception:
                pass

        super().save(*args, **kwargs)

        # Ensure relational ArrivingTeamMember records are synchronized
        self.sync_members_from_summit26()

        # Update team lead status
        if self.team_lead_email:
            try:
                TeamLead.objects.filter(email__iexact=self.team_lead_email).update(
                    filled_the_mandatory_form=True
                )
            except Exception:
                pass

    def delete(self, *args, **kwargs):
        lead_email = self.team_lead_email
        super().delete(*args, **kwargs)
        if lead_email:
            try:
                has_other = ArrivingDetails.objects.filter(team_lead_email__iexact=lead_email).exists()
                if not has_other:
                    TeamLead.objects.filter(email__iexact=lead_email).update(
                        filled_the_mandatory_form=False
                    )
            except Exception:
                pass


class ArrivingTeamMember(models.Model):
    arriving_details = models.ForeignKey(
        ArrivingDetails,
        on_delete=models.CASCADE,
        related_name="members",
        verbose_name="Arriving Details"
    )
    name = models.CharField(max_length=255, blank=True, default="")
    email = models.EmailField(blank=True, default="")
    gender = models.CharField(max_length=50, blank=True, default="")
    contact = models.CharField(max_length=20, blank=True, default="")
    esummit_id = models.CharField(max_length=100, blank=True, default="")

    class Meta:
        verbose_name = "Arriving Team Member"
        verbose_name_plural = "Arriving Team Members"

    def __str__(self):
        return f"{self.name or self.email} ({self.gender})"


class Hostel(models.Model):
    GENDER_CHOICES = (
        ("Boys", "Boys"),
        ("Girls", "Girls"),
    )
    HOSTEL_FOR_CHOICES = (
        ("Students", "Students"),
        ("School Students", "School Students"),
        ("Startups", "Startups"),
    )

    name = models.CharField(max_length=150, unique=True, verbose_name="Hostel Name")
    gender_type = models.CharField(
        max_length=50,
        choices=GENDER_CHOICES,
        default="Boys",
        verbose_name="Hostel Type",
    )
    hostel_for = models.CharField(
        max_length=50,
        choices=HOSTEL_FOR_CHOICES,
        default="Students",
        verbose_name="Hostel For",
        help_text="Designated category: Students, School Students, or Startups",
    )
    description = models.TextField(blank=True, default="", verbose_name="Description / Notes")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Hostel"
        verbose_name_plural = "Hostels"
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.gender_type})"

    @property
    def total_rooms_count(self):
        return self.rooms.count()

    @property
    def ready_rooms_count(self):
        return self.rooms.filter(status="Ready").count()

    @property
    def not_ready_rooms_count(self):
        return self.rooms.filter(status="Not Ready").count()


class Room(models.Model):
    STATUS_CHOICES = (
        ("Ready", "Ready"),
        ("Not Ready", "Not Ready"),
    )

    hostel = models.ForeignKey(
        Hostel,
        on_delete=models.CASCADE,
        related_name="rooms",
        verbose_name="Hostel",
    )
    room_number = models.CharField(max_length=50, verbose_name="Room Number")
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="Not Ready",
        verbose_name="Status",
        db_index=True,
    )
    capacity = models.IntegerField(default=2, verbose_name="Capacity")
    allotted_count = models.IntegerField(default=0, verbose_name="Allotted Count")
    remarks = models.CharField(max_length=255, blank=True, default="", verbose_name="Remarks")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Room"
        verbose_name_plural = "Rooms"
        ordering = ["hostel", "room_number"]
        unique_together = ("hostel", "room_number")

    def __str__(self):
        return f"{self.hostel.name} - Room {self.room_number} ({self.status})"


class RoomAllotment(models.Model):
    STATUS_CHOICES = (
        ("Allotted", "Allotted"),
        ("Partially Allotted", "Partially Allotted"),
        ("Pending", "Pending (No Ready Room)"),
        ("Checked In", "Checked In"),
        ("Cancelled", "Cancelled"),
    )

    team_name = models.CharField(max_length=255, primary_key=True, verbose_name="Team Name")
    team_lead_name = models.CharField(max_length=255, blank=True, default="", verbose_name="Team Lead Name")
    team_lead_email = models.EmailField(db_index=True, verbose_name="Team Lead Email")
    category = models.CharField(
        max_length=50,
        blank=True,
        default="Students",
        verbose_name="Category / Team Type",
        help_text="Students, School Students, or Startups",
    )
    arrival_date = models.CharField(max_length=100, blank=True, default="", verbose_name="Arrival Date")
    arrival_time = models.CharField(max_length=50, blank=True, default="", verbose_name="Arrival Time")
    arrival_datetime = models.DateTimeField(
        null=True, blank=True, db_index=True, verbose_name="Parsed Arrival DateTime"
    )

    total_members = models.IntegerField(default=0, verbose_name="Total Members")
    total_allotted = models.IntegerField(default=0, verbose_name="Total Allotted")
    total_pending = models.IntegerField(default=0, verbose_name="Total Pending")
    allotted_summary = models.CharField(max_length=255, blank=True, default="", verbose_name="Allotted Rooms Summary")
    status = models.CharField(max_length=50, choices=STATUS_CHOICES, default="Pending", verbose_name="Status")
    remarks = models.CharField(max_length=255, blank=True, default="", verbose_name="Remarks")

    # All members stored inside this one team record as structured JSON
    members_allotment_data = models.JSONField(
        default=list,
        blank=True,
        verbose_name="Members Allotment Data",
        help_text="Complete list of all team members and their room allotments"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Room Allotment"
        verbose_name_plural = "Room Allotments"
        ordering = ["arrival_datetime", "team_name"]

    def __str__(self):
        summary = f" - {self.allotted_summary}" if self.allotted_summary else ""
        return f"{self.team_name} ({self.status}){summary}"


class RoomAllotmentMember(models.Model):
    """
    Relational child model for members inside a team's RoomAllotment.
    Provides TabularInline in Django Admin under the team record.
    """
    STATUS_CHOICES = (
        ("Allotted", "Allotted"),
        ("Pending", "Pending"),
        ("Checked In", "Checked In"),
        ("Cancelled", "Cancelled"),
    )

    allotment = models.ForeignKey(
        RoomAllotment,
        on_delete=models.CASCADE,
        related_name="members",
        verbose_name="Team Allotment"
    )
    member_name = models.CharField(max_length=255, verbose_name="Member Name")
    member_email = models.EmailField(blank=True, default="", db_index=True, verbose_name="Member Email")
    member_gender = models.CharField(max_length=50, default="Male", verbose_name="Gender")
    member_contact = models.CharField(max_length=50, blank=True, default="", verbose_name="Contact")
    esummit_id = models.CharField(max_length=100, blank=True, default="", verbose_name="E-Summit ID")

    hostel = models.ForeignKey(
        Hostel,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="member_allotments",
        verbose_name="Allotted Hostel",
    )
    room = models.ForeignKey(
        Room,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="member_allotments",
        verbose_name="Allotted Room",
    )
    hostel_name = models.CharField(max_length=150, blank=True, default="", verbose_name="Hostel Name")
    room_number = models.CharField(max_length=50, blank=True, default="", verbose_name="Room Number")
    status = models.CharField(max_length=50, choices=STATUS_CHOICES, default="Pending", db_index=True, verbose_name="Status")
    remarks = models.CharField(max_length=255, blank=True, default="", verbose_name="Remarks")
    # Set when an admin places this member by hand. Auto-allotment runs (including a
    # forced "Auto-Allot Rooms") keep manually placed members where they are.
    is_manual = models.BooleanField(default=False, verbose_name="Manually Allotted")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Team Member Allotment"
        verbose_name_plural = "Team Member Allotments"
        ordering = ["allotment", "member_name"]

    def __str__(self):
        assigned = f"{self.hostel_name} Room {self.room_number}" if self.room_number else "Pending"
        return f"{self.allotment_id} - {self.member_name} ({assigned})"


class HospiQueueToken(models.Model):
    """
    Queue token allocated to a team lead upon scanning the hospitality desk QR.
    - Large teams (> 10 members): Window 3 (W3-1, W3-2, ...)
    - Regular teams (<= 10 members): Window 1 & Window 2 round-robin (W1-1, W2-1, W1-2, W2-2, ...)
    Tokens run continuously for the whole summit.
    """
    WINDOW_CHOICES = (
        ("W1", "Window 1"),
        ("W2", "Window 2"),
        ("W3", "Window 3"),
    )

    STATUS_CHOICES = (
        ("LOCKED", "Locked"),
        ("AT_DESK", "At Desk"),
        ("UNLOCKED", "Unlocked"),
        ("CHECKED_IN", "Checked In"),
    )

    team_name = models.CharField(max_length=255, unique=True, db_index=True, verbose_name="Team Name")
    team_lead_name = models.CharField(max_length=255, blank=True, default="", verbose_name="Team Lead Name")
    team_lead_email = models.EmailField(db_index=True, verbose_name="Team Lead Email")
    total_members = models.IntegerField(default=1, verbose_name="Total Members")
    window = models.CharField(max_length=10, choices=WINDOW_CHOICES, db_index=True, verbose_name="Window")
    window_sequence = models.IntegerField(verbose_name="Sequence Number in Window")
    token_string = models.CharField(max_length=25, unique=True, db_index=True, verbose_name="Token String")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="LOCKED", db_index=True, verbose_name="Queue Status")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Scanned At")
    unlocked_at = models.DateTimeField(null=True, blank=True, verbose_name="Unlocked At")

    class Meta:
        verbose_name = "Hospi Queue Token"
        verbose_name_plural = "Hospi Queue Tokens"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.token_string} ({self.window}) - {self.team_name} [{self.status}]"


class HospiQueueCounter(models.Model):
    """
    Singleton model to track continuous window sequences and round-robin state.
    """
    w1_counter = models.IntegerField(default=0, verbose_name="Window 1 Counter")
    w2_counter = models.IntegerField(default=0, verbose_name="Window 2 Counter")
    w3_counter = models.IntegerField(default=0, verbose_name="Window 3 Counter")
    last_regular_window = models.CharField(
        max_length=5,
        default="W2",
        verbose_name="Last Assigned Regular Window (W1 or W2)"
    )
    w1_serving_token = models.IntegerField(default=1, verbose_name="Window 1 Current Serving Token")
    w2_serving_token = models.IntegerField(default=1, verbose_name="Window 2 Current Serving Token")
    w3_serving_token = models.IntegerField(default=1, verbose_name="Window 3 Current Serving Token")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Hospi Queue Counter"
        verbose_name_plural = "Hospi Queue Counter"

    def __str__(self):
        return f"W1: {self.w1_counter} (Now: W1-{self.w1_serving_token}) | W2: {self.w2_counter} (Now: W2-{self.w2_serving_token}) | W3: {self.w3_counter} (Now: W3-{self.w3_serving_token})"

