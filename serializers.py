from rest_framework import serializers
from .models import *


class InvestorSerializer(serializers.ModelSerializer):
    class Meta:
        model = Investor
        fields = "__all__"


class InvestorProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = Investor
        # fields = '__all__'
        fields = ("name", "image")


class StartupSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Startup
        fields = "__all__"


class PortalControlSerializer(serializers.ModelSerializer):

    class Meta:
        model = PortalControl
        fields = "__all__"


class FundingSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Funding
        fields = ("investor", "startup", "funding", "final_submit")


class StartupFetchSerializer(serializers.ModelSerializer):
    total_bid = serializers.SerializerMethodField(read_only=True)

    get_total_bid = lambda self, obj: obj.total_bid

    class Meta:
        model = Startup
        fields = "__all__"


class FundingFetchSerializer(serializers.ModelSerializer):
    investor = InvestorProfileSerializer()

    class Meta:
        model = Funding
        fields = ("investor", "startup", "funding")


class StartupMinimalSerializer(serializers.ModelSerializer):
    total_bid = serializers.SerializerMethodField(read_only=True)

    get_total_bid = lambda self, obj: obj.total_bid

    class Meta:
        model = Startup
        fields = ("id", "name", "total_bid", "day")


class InvestorFundingsSerializer(serializers.ModelSerializer):
    startup = StartupMinimalSerializer()

    class Meta:
        model = Funding
        fields = ("startup", "funding")


# Bid History Serializers
class BidHistorySerializer(serializers.ModelSerializer):
    investor_name = serializers.CharField(source='investor.name', read_only=True)
    startup_name = serializers.CharField(source='startup.name', read_only=True)
    action_display = serializers.CharField(source='get_action_display', read_only=True)
    time_ago = serializers.SerializerMethodField()
    
    def get_time_ago(self, obj):
        from django.utils.timesince import timesince
        return timesince(obj.timestamp)
    
    class Meta:
        model = BidHistory
        fields = [
            'id', 'investor_name', 'startup_name', 'previous_amount', 
            'new_amount', 'amount_change', 'action', 'action_display',
            'timestamp', 'time_ago', 'total_startup_bids_at_time', 
            'investor_rank_at_time'
        ]


class BidSessionSerializer(serializers.ModelSerializer):
    investor_name = serializers.CharField(source='investor.name', read_only=True)
    startup_name = serializers.CharField(source='startup.name', read_only=True)
    duration_minutes = serializers.SerializerMethodField()
    
    def get_duration_minutes(self, obj):
        if obj.duration_seconds:
            return round(obj.duration_seconds / 60, 2)
        return 0
    
    class Meta:
        model = BidSession
        fields = [
            'id', 'investor_name', 'startup_name', 'session_start', 
            'session_end', 'duration_seconds', 'duration_minutes',
            'initial_bid', 'final_bid', 'total_bid_changes', 
            'max_bid_reached', 'is_active'
        ]


class BidAnalyticsSerializer(serializers.ModelSerializer):
    startup_name = serializers.CharField(source='startup.name', read_only=True)
    
    class Meta:
        model = BidAnalytics
        fields = [
            'startup_name', 'total_unique_bidders', 'total_bid_changes',
            'average_bid_amount', 'highest_single_bid', 'lowest_bid',
            'first_bid_time', 'last_bid_time', 'average_session_duration',
            'conversion_rate', 'bid_velocity', 'competitive_intensity'
        ]


class InvestorAnalyticsSerializer(serializers.ModelSerializer):
    investor_name = serializers.CharField(source='investor.name', read_only=True)
    risk_profile_display = serializers.CharField(source='get_risk_profile_display', read_only=True)
    
    class Meta:
        model = InvestorAnalytics
        fields = [
            'investor_name', 'total_startups_bid_on', 'total_bid_changes',
            'average_bid_amount', 'total_amount_invested', 'successful_investments',
            'investment_success_rate', 'preferred_bid_range_min', 'preferred_bid_range_max',
            'risk_profile', 'risk_profile_display', 'average_session_duration'
        ]