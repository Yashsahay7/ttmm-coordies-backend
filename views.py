from django.shortcuts import render
from .models import *
from django.views.decorators.csrf import csrf_exempt
from rest_framework.decorators import api_view, permission_classes
from typing import OrderedDict
from django.http.response import JsonResponse
from rest_framework.parsers import JSONParser
from rest_framework import viewsets
from rest_framework.authtoken.models import Token
from django.contrib.auth.models import User
from django.contrib.auth.hashers import check_password
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.views import TokenObtainPairView
from . import serializers
from django.template import loader
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.core.exceptions import ObjectDoesNotExist


class CustomTokenObtainPairView(TokenObtainPairView):
    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        if "access" in response.data:
            access_token = response.data["access"]
            # response.set_cookie(
            #     key=SIMPLE_JWT["AUTH_COOKIE"],
            #     value=access_token,
            #     httponly=True,
            #     secure=request.is_secure(),
            # )
        return response


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def bidding(request):
    data = request.data
    try:
        admin = Investor.objects.get(user__id=request.user.id)
        startup = Startup.objects.get(pk=data["startup"])
    except Exception as e:
        return JsonResponse({"success": False}, safe=False)

    portal_control = PortalControl.objects.get(control_name="ttmm")
    if (
        portal_control.current_startup != startup
        or not portal_control.allow_bids
        or portal_control.current_scene != 1
    ):
        return JsonResponse(
            {"success": False, "message": "Bid denied"}, status=400, safe=False
        )

    fund_amount = data["bid"]

    previous_funding = Funding.objects.filter(investor=admin, startup=startup)
    if len(previous_funding) == 0:
        funding = Funding(investor=admin, startup=startup, funding=fund_amount)
        funding.save()
    else:
        prev_fund = previous_funding[0]
        prev_fund.funding = fund_amount
        prev_fund.save()

    startup.refresh_from_db()

    return JsonResponse({"success": True, "total_bid": startup.total_bid}, safe=False)


@api_view(["GET"])
def portal_control(request):
    portal = PortalControl.objects.get(control_name="ttmm")
    portal_ser = serializers.PortalControlSerializer(portal, many=False)
    resp_data = portal_ser.data
    resp_data["total_bid"] = (
        portal.current_startup.total_bid if portal.current_startup else 0
    )

    return JsonResponse(resp_data, safe=False)


@api_view(["GET"])
def investor_fetch(request):
    investor = Investor.objects.all()
    try:
        investor_ser = serializers.InvestorSerializer(investor, many=True)
    except:
        investor_ser = serializers.InvestorSerializer(investor, many=False)

    return Response(investor_ser.data)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_investor_profile(request):
    try:
        investor = Investor.objects.get(user=request.user)
        investor_ser = serializers.InvestorProfileSerializer(investor)
    except:
        return Response({"success": False})

    return Response(investor_ser.data)


@api_view(["GET"])
def startup_fetch(request):
    startup = Startup.objects.all()
    start_ser = serializers.StartupFetchSerializer(startup, many=True)
    return Response(start_ser.data)


@api_view(["GET"])
def get_funded_investors(request):
    portal_control = PortalControl.objects.get(control_name="ttmm")
    if portal_control.current_startup is None:
        return Response({"success": False})
    fundings = Funding.objects.filter(startup=portal_control.current_startup)
    # Return list of IDs of investors who have funded the startup
    funded_investors = fundings.values_list("investor", flat=True)
    return JsonResponse(funded_investors)


@api_view(["GET"])
def funding_fetch(request):
    control = PortalControl.objects.get(control_name="ttmm")
    startup = Startup.objects.filter(pk=control.current_startup.pk)
    start_ser = serializers.StartupFetchSerializer(startup, many=True)
    return Response(start_ser.data)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_own_funding(request):
    control = PortalControl.objects.get(control_name="ttmm")
    try:
        funding = Funding.objects.get(
            startup=control.current_startup, investor__user__id=request.user.id
        )
        return Response({"success": True, "has_bid": True, "bid": funding.funding})
    except ObjectDoesNotExist:
        return Response({"success": True, "has_bid": False})
    except:
        return Response({"success": False})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_investor_funded_startups(request):
    try:
        funding = Funding.objects.filter(investor__user__id=request.user.id)
        funding_ser = serializers.InvestorFundingsSerializer(
            funding, many=True, context={"request": request}
        )
        return Response(funding_ser.data)
    except ObjectDoesNotExist:
        return Response({"success": True, "has_bid": False})
    except Exception as err:
        print(err)
        return Response({"success": False})


@api_view(["GET"])
def get_startup_investors(request):
    try:
        portal_control = PortalControl.objects.get(control_name="ttmm")
        if portal_control.current_startup is None:
            return Response({"success": False})
        fundings = Funding.objects.filter(startup=portal_control.current_startup)
        # Return list of IDs of investors who have funded the startup
        funded_investors = fundings.values_list("investor", flat=True)
        # return JsonResponse(funded_investors)
        return Response(
            {
                "investors": funded_investors,
                "total_bid": portal_control.current_startup.total_bid,
            }
        )
    except Exception as err:
        print(err)
        return Response({"success": False})


# Bid History Views
@api_view(["GET"])
def bid_history_all(request):
    """Get all bid history with pagination"""
    history = BidHistory.objects.all()[:100]  # Limit to recent 100
    serializer = serializers.BidHistorySerializer(history, many=True)
    return Response(serializer.data)


@api_view(["GET"])
def bid_history_startup(request, startup_id):
    """Get bid history for specific startup"""
    try:
        startup = Startup.objects.get(id=startup_id)
        history = BidHistory.objects.filter(startup=startup)[:50]
        serializer = serializers.BidHistorySerializer(history, many=True)
        return Response({
            "startup_name": startup.name,
            "history": serializer.data,
            "total_entries": BidHistory.objects.filter(startup=startup).count()
        })
    except Startup.DoesNotExist:
        return Response({"error": "Startup not found"}, status=404)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def bid_history_investor(request):
    """Get bid history for current investor"""
    try:
        investor = Investor.objects.get(user=request.user)
        history = BidHistory.objects.filter(investor=investor)[:50]
        serializer = serializers.BidHistorySerializer(history, many=True)
        return Response({
            "investor_name": investor.name,
            "history": serializer.data,
            "total_entries": BidHistory.objects.filter(investor=investor).count()
        })
    except Investor.DoesNotExist:
        return Response({"error": "Investor profile not found"}, status=404)


@api_view(["GET"])
def live_bid_feed(request):
    """Real-time bid feed for current startup"""
    try:
        portal_control = PortalControl.objects.get(control_name="ttmm")
        if not portal_control.current_startup:
            return Response({"message": "No active startup"})
        
        # Get recent bid history for current startup
        recent_history = BidHistory.objects.filter(
            startup=portal_control.current_startup
        )[:20]
        
        serializer = serializers.BidHistorySerializer(recent_history, many=True)
        
        return Response({
            "startup": portal_control.current_startup.name,
            "total_bid": portal_control.current_startup.total_bid,
            "recent_activity": serializer.data,
            "active_bidders": BidSession.objects.filter(
                startup=portal_control.current_startup,
                is_active=True
            ).count()
        })
    except Exception as err:
        return Response({"error": str(err)}, status=500)


@api_view(["GET"])
def bid_analytics_startup(request, startup_id):
    """Get analytics for specific startup"""
    try:
        startup = Startup.objects.get(id=startup_id)
        analytics, created = BidAnalytics.objects.get_or_create(startup=startup)
        serializer = serializers.BidAnalyticsSerializer(analytics)
        
        # Additional real-time stats
        recent_activity = BidHistory.objects.filter(startup=startup).count()
        active_sessions = BidSession.objects.filter(startup=startup, is_active=True).count()
        
        return Response({
            "analytics": serializer.data,
            "real_time": {
                "recent_activity_count": recent_activity,
                "active_sessions": active_sessions,
                "current_total_bid": startup.total_bid
            }
        })
    except Startup.DoesNotExist:
        return Response({"error": "Startup not found"}, status=404)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def bid_analytics_investor(request):
    """Get analytics for current investor"""
    try:
        investor = Investor.objects.get(user=request.user)
        analytics, created = InvestorAnalytics.objects.get_or_create(investor=investor)
        serializer = serializers.InvestorAnalyticsSerializer(analytics)
        
        # Additional insights
        recent_sessions = BidSession.objects.filter(investor=investor)[:5]
        session_serializer = serializers.BidSessionSerializer(recent_sessions, many=True)
        
        return Response({
            "analytics": serializer.data,
            "recent_sessions": session_serializer.data,
            "current_active_sessions": BidSession.objects.filter(
                investor=investor, is_active=True
            ).count()
        })
    except Investor.DoesNotExist:
        return Response({"error": "Investor profile not found"}, status=404)


@api_view(["GET"])
def bid_leaderboard(request):
    """Get bidding leaderboards"""
    # Top investors by total investment
    top_investors = InvestorAnalytics.objects.order_by('-total_amount_invested')[:10]
    investor_serializer = serializers.InvestorAnalyticsSerializer(top_investors, many=True)
    
    # Most competitive startups
    top_startups = BidAnalytics.objects.order_by('-competitive_intensity')[:10]
    startup_serializer = serializers.BidAnalyticsSerializer(top_startups, many=True)
    
    # Recent big moves
    big_moves = BidHistory.objects.filter(
        amount_change__gte=10  # Significant bid changes
    ).order_by('-timestamp')[:10]
    history_serializer = serializers.BidHistorySerializer(big_moves, many=True)
    
    return Response({
        "top_investors": investor_serializer.data,
        "most_competitive_startups": startup_serializer.data,
        "recent_big_moves": history_serializer.data
    })


@api_view(["GET"])
def bid_timeline(request):
    """Get chronological timeline of all bidding activity"""
    timeline = BidHistory.objects.select_related(
        'investor', 'startup'
    ).order_by('-timestamp')[:50]
    
    serializer = serializers.BidHistorySerializer(timeline, many=True)
    
    return Response({
        "timeline": serializer.data,
        "total_activities": BidHistory.objects.count(),
        "active_investors": BidSession.objects.filter(is_active=True).count()
    })


@api_view(["GET"])
def bid_statistics(request):
    """Get overall platform statistics"""
    total_bids = BidHistory.objects.count()
    total_investors = Investor.objects.count()
    total_startups = Startup.objects.count()
    total_funding = Funding.objects.aggregate(Sum('funding'))['funding__sum'] or 0
    
    # Recent activity (last 24 hours)
    from datetime import timedelta
    recent_activity = BidHistory.objects.filter(
        timestamp__gte=timezone.now() - timedelta(hours=24)
    ).count()
    
    # Success rate
    try:
        portal = PortalControl.objects.get(control_name="ttmm")
        required_amount = portal.required_bidding_amount
    except PortalControl.DoesNotExist:
        required_amount = 35  # fallback
    
    funded_startups = Startup.objects.filter(
        total_bid__gte=required_amount
    ).count()
    success_rate = (funded_startups / total_startups * 100) if total_startups > 0 else 0
    
    return Response({
        "total_bids": total_bids,
        "total_investors": total_investors,
        "total_startups": total_startups,
        "total_funding": total_funding,
        "recent_activity_24h": recent_activity,
        "funded_startups": funded_startups,
        "success_rate": round(success_rate, 2),
        "average_bid_per_startup": round(total_funding / total_startups, 2) if total_startups > 0 else 0
    })

@api_view(["GET"])
def portal_settings(request):
    """Get portal configuration settings"""
    try:
        portal = PortalControl.objects.get(control_name="ttmm")
        return Response({
            "required_bidding_amount": portal.required_bidding_amount,
            "current_day": portal.day,
            "allow_bids": portal.allow_bids,
            "current_scene": portal.current_scene,
            "current_startup": portal.current_startup.name if portal.current_startup else None
        })
    except PortalControl.DoesNotExist:
        return Response({
            "required_bidding_amount": 35,
            "current_day": 1,
            "allow_bids": False,
            "current_scene": 0,
            "current_startup": None
        })