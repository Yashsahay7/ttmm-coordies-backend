from django.db import models
from django.db.models import Sum, Max, Min, Avg, Count
from django.contrib.auth import get_user_model
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver
from django.utils import timezone
from django.core.validators import MinValueValidator

# from channels.layers import get_channel_layer
# from asgiref.sync import async_to_sync
User = get_user_model()

# channel_layer = get_channel_layer()

# Create your models here.
# creating model for ttmm


def upload_image(instance, filename):
    ext = filename.split(".")[-1]
    filename = "%s-%s.%s" % (instance.__class__.__name__, instance.id, ext)
    return "/".join([filename])


def upload_ppt(instance, filename):
    ext = filename.split(".")[-1]
    filename = "acco-%s.%s" % (instance.id, ext)
    return "/".join([filename])


class Investor(models.Model):
    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name="ttmm_26_investor"
    )
    name = models.CharField(max_length=300)
    image = models.FileField(upload_to=upload_image, blank=True, null=True)

    def __str__(self):
        return self.name

    @property
    def total_funding(self):
        total = self.fundings.aggregate(Sum("amount"))["amount__sum"]
        return total if total else 0


day_choices = (
    (1, "Day 1"),
    (2, "Day 2"),
)


class Startup(models.Model):
    name = models.CharField(max_length=300)
    day = models.IntegerField(choices=day_choices)
    image = models.FileField(upload_to=upload_image, blank=True)
    ppt = models.FileField(upload_to=upload_ppt, blank=True)
    bid_overview = models.TextField(blank=True, max_length=512)

    @property
    def total_bid(self):
        total = Funding.objects.filter(startup=self).aggregate(Sum("funding"))[
            "funding__sum"
        ]
        return total if total else 0

    @property
    def is_funded(self):
        try:
            portal = PortalControl.objects.get(control_name="ttmm")
            return self.total_bid >= portal.required_bidding_amount
        except PortalControl.DoesNotExist:
            return self.total_bid >= 35  # fallback

    def __str__(self):
        return self.name


choices = (
    (0, "none"),
    (1, "bidding"),
    (2, "after_bidding"),
)


class PortalControlManager(models.Manager):
    _ttmm = None
    _total_bid = None

    def get_ttmm(self):
        if self._ttmm is None:
            self._ttmm = self.get(control_name="ttmm")
        return self._ttmm

    def get_total_bid(self):
        if self._total_bid is None:
            curr_startup = self.get_ttmm().current_startup
            self._total_bid = curr_startup.total_bid if curr_startup else None
        return self._total_bid


class PortalControl(models.Model):
    control_name = models.CharField(null=True, blank=True, max_length=30)
    day = models.IntegerField(choices=day_choices)
    current_scene = models.IntegerField(choices=choices)
    current_startup = models.ForeignKey(
        Startup, on_delete=models.RESTRICT, null=True, blank=True
    )
    allow_bids = models.BooleanField(default=False)
    force_reload = models.BooleanField(default=False)
    required_bidding_amount = models.IntegerField(default=35)

    objects = PortalControlManager()

    __str__ = lambda self: self.control_name


@receiver(pre_save, sender=PortalControl, dispatch_uid="portal_control_pre_save_26")
def pre_save_portal_control(sender, instance, **kwargs):
    if instance.control_name == "ttmm":
        if instance.current_scene != 1:
            instance.allow_bids = True


@receiver(post_save, sender=PortalControl, dispatch_uid="portal_control_changed_26")
def portal_control_changed(sender, instance, created, **kwargs):
    if not created:
        if instance.control_name == "ttmm":
            sender.objects._ttmm = instance
            sender.objects._total_bid = (
                instance.current_startup.total_bid if instance.current_startup else None
            )
            # data = {
            #     "type": "portal.control",
            #     "instance": instance,
            #     "total_bid": (
            #         instance.current_startup.total_bid
            #         if instance.current_startup
            #         else None
            #     ),
            # }
            # async_to_sync(channel_layer.group_send)("investors", data)
            # async_to_sync(channel_layer.group_send)("public", data)


class FundingManager(models.Manager):
    _funded_investors = None

    def get_funded_investors(self):
        if self._funded_investors is None:
            portal_control = PortalControl.objects.get_ttmm()
            if portal_control.current_startup is not None:
                fundings = self.filter(startup=portal_control.current_startup)
                # Return list of IDs of investors who have funded the startup
                self._funded_investors = fundings.values_list("investor", flat=True)
        return self._funded_investors


class Funding(models.Model):
    investor = models.ForeignKey(Investor, on_delete=models.CASCADE)
    startup = models.ForeignKey(Startup, on_delete=models.CASCADE)
    funding = models.IntegerField(blank=True, default=0)
    final_submit = models.BooleanField(blank=True, default=False)

    objects = FundingManager()

    __str__ = lambda self: f"{self.investor.name} -> {self.startup.name}"


# Bid History Tracking Models

class BidHistory(models.Model):
    """Track every bid change with timestamp and context"""
    ACTION_CHOICES = [
        ('CREATE', 'Initial Bid'),
        ('UPDATE', 'Bid Updated'),
        ('INCREASE', 'Bid Increased'),
        ('DECREASE', 'Bid Decreased'),
        ('WITHDRAW', 'Bid Withdrawn'),
        ('FINAL', 'Final Submit'),
    ]
    
    investor = models.ForeignKey(Investor, on_delete=models.CASCADE, related_name='bid_history')
    startup = models.ForeignKey(Startup, on_delete=models.CASCADE, related_name='bid_history')
    funding = models.ForeignKey(Funding, on_delete=models.CASCADE, related_name='history')
    
    # Bid details
    previous_amount = models.IntegerField(default=0)
    new_amount = models.IntegerField(validators=[MinValueValidator(0)])
    amount_change = models.IntegerField(default=0)  # new - previous
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    
    # Context information
    timestamp = models.DateTimeField(auto_now_add=True)
    session_id = models.CharField(max_length=100, blank=True)  # Browser session
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    
    # Event context
    portal_scene = models.IntegerField(choices=choices, null=True)
    total_startup_bids_at_time = models.IntegerField(default=0)
    investor_rank_at_time = models.IntegerField(null=True)  # Rank among all investors for this startup
    
    class Meta:
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['investor', 'startup', '-timestamp']),
            models.Index(fields=['startup', '-timestamp']),
            models.Index(fields=['-timestamp']),
        ]
    
    def __str__(self):
        return f"{self.investor.name} -> {self.startup.name}: {self.get_action_display()} (₹{self.new_amount})"


class BidSession(models.Model):
    """Track bidding sessions for analytics"""
    investor = models.ForeignKey(Investor, on_delete=models.CASCADE, related_name='bid_sessions')
    startup = models.ForeignKey(Startup, on_delete=models.CASCADE, related_name='bid_sessions')
    
    # Session details
    session_start = models.DateTimeField(auto_now_add=True)
    session_end = models.DateTimeField(null=True, blank=True)
    duration_seconds = models.IntegerField(null=True, blank=True)
    
    # Bidding behavior
    initial_bid = models.IntegerField(default=0)
    final_bid = models.IntegerField(default=0)
    total_bid_changes = models.IntegerField(default=0)
    max_bid_reached = models.IntegerField(default=0)
    
    # Engagement metrics
    page_views = models.IntegerField(default=1)
    time_spent_viewing = models.IntegerField(default=0)  # seconds
    bid_hesitation_time = models.IntegerField(default=0)  # time between bid changes
    
    is_active = models.BooleanField(default=True)
    
    class Meta:
        ordering = ['-session_start']
        unique_together = ['investor', 'startup', 'session_start']
    
    def save(self, *args, **kwargs):
        if self.session_end and self.session_start:
            self.duration_seconds = (self.session_end - self.session_start).seconds
        super().save(*args, **kwargs)
    
    def __str__(self):
        return f"{self.investor.name} session on {self.startup.name}"


class BidAnalytics(models.Model):
    """Aggregated analytics for startups and investors"""
    startup = models.OneToOneField(Startup, on_delete=models.CASCADE, related_name='analytics')
    
    # Bid statistics
    total_unique_bidders = models.IntegerField(default=0)
    total_bid_changes = models.IntegerField(default=0)
    average_bid_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    median_bid_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    highest_single_bid = models.IntegerField(default=0)
    lowest_bid = models.IntegerField(default=0)
    
    # Time-based analytics
    first_bid_time = models.DateTimeField(null=True, blank=True)
    last_bid_time = models.DateTimeField(null=True, blank=True)
    peak_bidding_hour = models.IntegerField(null=True, blank=True)  # Hour of day (0-23)
    average_session_duration = models.IntegerField(default=0)  # seconds
    
    # Engagement metrics
    total_page_views = models.IntegerField(default=0)
    bounce_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)  # % who bid once and left
    conversion_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)  # % who finalized bids
    
    # Competition metrics
    bid_velocity = models.DecimalField(max_digits=10, decimal_places=2, default=0)  # bids per minute
    competitive_intensity = models.DecimalField(max_digits=5, decimal_places=2, default=0)  # bid changes per investor
    
    last_updated = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return f"Analytics for {self.startup.name}"


class InvestorAnalytics(models.Model):
    """Analytics for individual investors"""
    investor = models.OneToOneField(Investor, on_delete=models.CASCADE, related_name='analytics')
    
    # Bidding behavior
    total_startups_viewed = models.IntegerField(default=0)
    total_startups_bid_on = models.IntegerField(default=0)
    total_bid_changes = models.IntegerField(default=0)
    average_bid_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    total_amount_invested = models.IntegerField(default=0)
    
    # Decision patterns
    average_time_to_first_bid = models.IntegerField(default=0)  # seconds
    average_session_duration = models.IntegerField(default=0)
    bid_change_frequency = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    
    # Success metrics
    successful_investments = models.IntegerField(default=0)  # funded startups
    investment_success_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    
    # Behavioral insights
    preferred_bid_range_min = models.IntegerField(default=0)
    preferred_bid_range_max = models.IntegerField(default=0)
    most_active_day = models.IntegerField(choices=day_choices, null=True, blank=True)
    risk_profile = models.CharField(max_length=20, choices=[
        ('CONSERVATIVE', 'Conservative'),
        ('MODERATE', 'Moderate'),
        ('AGGRESSIVE', 'Aggressive'),
    ], default='MODERATE')
    
    last_updated = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return f"Analytics for {self.investor.name}"


@receiver(post_save, sender=Funding, dispatch_uid="funding_post_save_26")
def funding_post_save(sender, instance, created, **kwargs):
    portal_control = PortalControl.objects.get(control_name="ttmm")
    if instance.startup != portal_control.current_startup:
        return
    fundings = sender.objects.filter(startup=instance.startup)
    # Return list of IDs of investors who have funded the startup
    sender.objects._funded_investors = fundings.values_list("investor", flat=True)
    PortalControl.objects._total_bid = (
        instance.startup.total_bid if instance.startup is not None else None
    )
    # data = {
    #     "type": "portal.funding",
    #     "instance": instance,
    #     "total_bid": instance.startup.total_bid,
    #     "funded_investors": list(funded_investors),
    # }
    # # async_to_sync(channel_layer.group_send)("investors", data)
    # async_to_sync(channel_layer.group_send)("public", data)


# Signal to create bid history entries
@receiver(post_save, sender=Funding, dispatch_uid="create_bid_history_26")
def create_bid_history(sender, instance, created, **kwargs):
    """Create bid history entry whenever funding changes"""
    # Get previous funding amount
    previous_amount = 0
    if not created:
        # Get the previous amount from the last history entry
        last_history = BidHistory.objects.filter(
            investor=instance.investor, 
            startup=instance.startup
        ).first()
        if last_history:
            previous_amount = last_history.new_amount
    
    # Determine action type
    action = 'CREATE' if created else 'UPDATE'
    if not created:
        if instance.funding > previous_amount:
            action = 'INCREASE'
        elif instance.funding < previous_amount:
            action = 'DECREASE'
        elif instance.final_submit:
            action = 'FINAL'
    
    # Get current portal context
    try:
        portal = PortalControl.objects.get(control_name="ttmm")
        current_scene = portal.current_scene
        total_bids = portal.current_startup.total_bid if portal.current_startup else 0
    except:
        current_scene = None
        total_bids = 0
    
    # Calculate investor rank
    startup_fundings = Funding.objects.filter(startup=instance.startup).order_by('-funding')
    investor_rank = None
    for i, funding in enumerate(startup_fundings, 1):
        if funding.investor == instance.investor:
            investor_rank = i
            break
    
    # Create history entry
    BidHistory.objects.create(
        investor=instance.investor,
        startup=instance.startup,
        funding=instance,
        previous_amount=previous_amount,
        new_amount=instance.funding,
        amount_change=instance.funding - previous_amount,
        action=action,
        portal_scene=current_scene,
        total_startup_bids_at_time=total_bids,
        investor_rank_at_time=investor_rank
    )
    
    # Update or create bid session
    session, created = BidSession.objects.get_or_create(
        investor=instance.investor,
        startup=instance.startup,
        is_active=True,
        defaults={
            'initial_bid': instance.funding,
            'final_bid': instance.funding,
            'max_bid_reached': instance.funding,
        }
    )
    
    if not created:
        session.final_bid = instance.funding
        session.total_bid_changes += 1
        session.max_bid_reached = max(session.max_bid_reached, instance.funding)
        if instance.final_submit:
            session.session_end = timezone.now()
            session.is_active = False
        session.save()


# Signal to update analytics
@receiver(post_save, sender=BidHistory, dispatch_uid="update_analytics_26")
def update_analytics(sender, instance, created, **kwargs):
    """Update analytics when new bid history is created"""
    if not created:
        return
    
    # Update startup analytics
    startup_analytics, created = BidAnalytics.objects.get_or_create(
        startup=instance.startup
    )
    
    # Recalculate startup analytics
    startup_fundings = Funding.objects.filter(startup=instance.startup)
    startup_history = BidHistory.objects.filter(startup=instance.startup)
    
    startup_analytics.total_unique_bidders = startup_fundings.count()
    startup_analytics.total_bid_changes = startup_history.count()
    
    if startup_fundings.exists():
        amounts = startup_fundings.values_list('funding', flat=True)
        startup_analytics.average_bid_amount = sum(amounts) / len(amounts)
        startup_analytics.highest_single_bid = max(amounts)
        startup_analytics.lowest_bid = min([a for a in amounts if a > 0]) if any(a > 0 for a in amounts) else 0
    
    if startup_history.exists():
        startup_analytics.first_bid_time = startup_history.last().timestamp
        startup_analytics.last_bid_time = startup_history.first().timestamp
    
    startup_analytics.save()
    
    # Update investor analytics
    investor_analytics, created = InvestorAnalytics.objects.get_or_create(
        investor=instance.investor
    )
    
    # Recalculate investor analytics
    investor_fundings = Funding.objects.filter(investor=instance.investor)
    investor_history = BidHistory.objects.filter(investor=instance.investor)
    
    investor_analytics.total_startups_bid_on = investor_fundings.count()
    investor_analytics.total_bid_changes = investor_history.count()
    investor_analytics.total_amount_invested = sum(investor_fundings.values_list('funding', flat=True))
    
    if investor_fundings.exists():
        amounts = investor_fundings.values_list('funding', flat=True)
        investor_analytics.average_bid_amount = sum(amounts) / len(amounts)
        investor_analytics.preferred_bid_range_min = min(amounts)
        investor_analytics.preferred_bid_range_max = max(amounts)
    
    # Calculate success rate
    try:
        portal = PortalControl.objects.get(control_name="ttmm")
        required_amount = portal.required_bidding_amount
    except PortalControl.DoesNotExist:
        required_amount = 35  # fallback
    
    # total_bid is a Python property, not a DB column, so it can't be used in .filter()
    successful = sum(
        1
        for f in investor_fundings.select_related("startup")
        if f.startup.total_bid >= required_amount
    )
    total = investor_fundings.count()
    investor_analytics.successful_investments = successful
    investor_analytics.investment_success_rate = (successful / total * 100) if total > 0 else 0
    
    investor_analytics.save()
