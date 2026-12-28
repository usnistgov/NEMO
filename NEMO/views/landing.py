import datetime
from datetime import timedelta
from urllib.parse import unquote, urlsplit

import requests
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import redirect, render
from django.template import Context, Template
from django.urls import NoReverseMatch, Resolver404, resolve, reverse
from django.utils import timezone
from django.views.decorators.http import require_GET

from NEMO.models import Alert, LandingPageChoice, Reservation, Resource, UsageEvent, User
from NEMO.views.alerts import mark_alerts_as_expired
from NEMO.views.area_access import able_to_self_log_in_to_area, able_to_self_log_out_of_area
from NEMO.views.customization import ApplicationCustomization, UserCustomization
from NEMO.views.notifications import delete_expired_notifications


@login_required
@require_GET
def landing(request):
    user: User = request.user
    mark_alerts_as_expired()
    delete_expired_notifications()
    if not request.META.get("HTTP_REFERER") and user.get_preferences().login_redirect_url:
        return redirect(user.get_preferences().login_redirect_url)
    usage_events = UsageEvent.objects.filter(operator=user.id, end=None).prefetch_related("tool", "project")
    tools_in_use = [u.tool.tool_or_parent_id() for u in usage_events]
    fifteen_minutes_from_now = timezone.now() + timedelta(minutes=15)
    landing_page_choices = LandingPageChoice.objects.all()
    if request.device == "desktop":
        landing_page_choices = landing_page_choices.exclude(hide_from_desktop_computers=True)
    if request.device == "mobile":
        landing_page_choices = landing_page_choices.exclude(hide_from_mobile_devices=True)
    landing_page_choices = [
        landing_page_choice
        for landing_page_choice in landing_page_choices
        if landing_page_choice.can_user_view(user) and landing_page_choice.external_url() is not None
    ]

    if not settings.ALLOW_CONDITIONAL_URLS:
        # validate all urls
        landing_page_choices = [
            landing_page_choice
            for landing_page_choice in landing_page_choices
            if valid_url_for_landing(landing_page_choice.url)
        ]

    upcoming_reservations = (
        Reservation.objects.filter(user=user.id, end__gt=timezone.now(), cancelled=False, missed=False, shortened=False)
        .exclude(tool_id__in=tools_in_use, start__lte=fifteen_minutes_from_now)
        .exclude(ancestor__shortened=True)
    )
    if user.in_area():
        upcoming_reservations = upcoming_reservations.exclude(
            area=user.area_access_record().area, start__lte=fifteen_minutes_from_now
        )
    upcoming_reservations = upcoming_reservations.order_by("start")[:3]

    show_access_expiration_banner = False
    expiration_warning = UserCustomization.get_int("user_access_expiration_banner_warning")
    expiration_danger = UserCustomization.get_int("user_access_expiration_banner_danger")
    if user.access_expiration and (expiration_warning or expiration_danger):
        access_expiration_datetime = datetime.datetime.combine(user.access_expiration, datetime.time.min).astimezone()
        if expiration_warning and access_expiration_datetime < timezone.now() + timedelta(days=expiration_warning):
            show_access_expiration_banner = "warning"
        if expiration_danger and access_expiration_datetime < timezone.now() + timedelta(days=expiration_danger):
            show_access_expiration_banner = "danger"

    dictionary = {
        "show_access_expiration_banner": show_access_expiration_banner,
        "now": timezone.now(),
        "alerts": Alert.objects.filter(
            Q(user=None) | Q(user=user), debut_time__lte=timezone.now(), expired=False, deleted=False
        ),
        "usage_events": usage_events,
        "upcoming_reservations": upcoming_reservations,
        "disabled_resources": Resource.objects.filter(available=False),
        "landing_page_choices": landing_page_choices,
        "self_log_in": able_to_self_log_in_to_area(request.user),
        "self_log_out": able_to_self_log_out_of_area(request.user),
        "facility_rules_required_message": Template(
            ApplicationCustomization.get("facility_rules_required_message")
        ).render(Context()),
        "user_access_expiration_banner_message": Template(
            UserCustomization.get("user_access_expiration_banner_message")
        ).render(
            Context(
                {"show_access_expiration_banner": show_access_expiration_banner, "now": timezone.now(), "user": user}
            )
        ),
    }
    return render(request, "landing.html", dictionary)


def valid_url_for_landing(url: str) -> bool:
    if not url:
        return False

    if not url.startswith("/"):
        try:
            reverse(url)
            return True
        except NoReverseMatch:
            pass

    parsed_url = urlsplit(url)
    if parsed_url.scheme or parsed_url.netloc:
        # External URL, let's check if it exists
        try:
            response = requests.head(url, timeout=0.3)
            if response.status_code > 400:
                return False
        except Exception:
            return False
        return True

    if not url.startswith("/"):
        return False

    # Internal URL. Let's check if it resolves, excluding query and fragment.
    path = unquote(parsed_url.path)
    try:
        resolve(path)
    except Resolver404:
        if not settings.APPEND_SLASH or path.endswith("/"):
            return False
        try:
            resolve(f"{path}/")
        except Resolver404:
            return False
    return True
