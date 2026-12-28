from datetime import UTC, date, datetime, timedelta
from unittest import mock

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from NEMO.models import Reservation, Tool
from NEMO.templatetags.custom_tags_and_filters import wall_clock_ms
from NEMO.tests.test_utilities import NEMOTestCaseMixin, create_user_and_project
from NEMO.utilities import localize


class TestMobileReservationsTimezone(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        self.user, self.project = create_user_and_project()
        self.user.training_required = False
        self.user.save()
        self.tool = Tool.objects.create(name="Test Lithography Tool", _category="Lithography")
        self.user.qualifications.add(self.tool)

    def test_new_reservation_defaults_to_facility_date_and_includes_active_reservation(self):
        # 2026-12-20 01:35 UTC is already Dec 20 in UTC/Europe, but still Dec 19 (8:35 PM EST) in America/New_York
        fixed_now = datetime(2026, 12, 20, 1, 35, tzinfo=UTC)
        in_progress_start = localize(datetime(2026, 12, 19, 20, 5))
        in_progress_end = localize(datetime(2026, 12, 19, 21, 0))
        future_start = localize(datetime(2026, 12, 19, 21, 30))
        future_end = localize(datetime(2026, 12, 19, 22, 0))

        in_progress_res = Reservation.objects.create(
            user=self.user,
            creator=self.user,
            tool=self.tool,
            project=self.project,
            start=in_progress_start,
            end=in_progress_end,
            short_notice=False,
        )
        future_res = Reservation.objects.create(
            user=self.user,
            creator=self.user,
            tool=self.tool,
            project=self.project,
            start=future_start,
            end=future_end,
            short_notice=False,
        )

        self.login_as(self.user)
        with mock.patch.object(timezone, "now", return_value=fixed_now):
            response = self.client.get(
                reverse("new_reservation", kwargs={"item_type": "tool", "item_id": self.tool.id})
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["date"], date(2026, 12, 19))
        self.assertIn(in_progress_res, response.context["item_reservation_times"])
        self.assertIn(future_res, response.context["item_reservation_times"])
        self.assertContains(response, "America/New_York")
        # Reservation times are rendered as facility wall-clock milliseconds (8:05 PM on Dec 19, as if it was UTC)
        self.assertContains(response, f"[{wall_clock_ms(datetime(2026, 12, 19, 20, 5))}, ")

    def test_wall_clock_ms(self):
        # 8:05 PM EST on Dec 19 is 1:05 AM UTC on Dec 20, but the wall clock value is 8:05 PM Dec 19 "as UTC"
        expected = int(datetime(2026, 12, 19, 20, 5, tzinfo=UTC).timestamp() * 1000)
        self.assertEqual(wall_clock_ms(datetime(2026, 12, 20, 1, 5, tzinfo=UTC)), expected)
        self.assertEqual(wall_clock_ms(localize(datetime(2026, 12, 19, 20, 5))), expected)
        # naive datetimes are considered already local
        self.assertEqual(wall_clock_ms(datetime(2026, 12, 19, 20, 5)), expected)

    def test_view_calendar_uses_facility_timezone_near_midnight(self):
        # 2026-12-20 01:35 UTC is Dec 19 8:35 PM in America/New_York
        fixed_now = datetime(2026, 12, 20, 1, 35, tzinfo=UTC)
        evening_res = Reservation.objects.create(
            user=self.user,
            creator=self.user,
            tool=self.tool,
            project=self.project,
            start=localize(datetime(2026, 12, 19, 21, 0)),
            end=localize(datetime(2026, 12, 19, 22, 0)),
            short_notice=False,
        )

        self.login_as(self.user)
        with mock.patch.object(timezone, "now", return_value=fixed_now):
            response = self.client.get(reverse("view_calendar", kwargs={"item_type": "tool", "item_id": self.tool.id}))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["current_day_string"], "2026-12-19")
        self.assertIn(evening_res, response.context["events"])
        self.assertContains(response, "America/New_York")

    def test_make_reservation_uses_facility_timezone(self):
        target_day = (timezone.localdate() + timedelta(days=2)).strftime("%Y-%m-%d")
        self.login_as(self.user)
        response = self.client.post(
            reverse("make_reservation"),
            {
                "item_type": "tool",
                "item_id": self.tool.id,
                "project_id": self.project.id,
                "date": target_day,
                "start": "13:30",
                "end": "14:00",
            },
        )
        self.assertEqual(response.status_code, 200)
        reservation = Reservation.objects.get(tool=self.tool)
        local_start = timezone.localtime(reservation.start)
        local_end = timezone.localtime(reservation.end)
        self.assertEqual(local_start.strftime("%Y-%m-%d %H:%M"), f"{target_day} 13:30")
        self.assertEqual(local_end.strftime("%Y-%m-%d %H:%M"), f"{target_day} 14:00")

    def test_kiosk_tool_reservation_includes_active_reservation_and_utc_wall_clock(self):
        kiosk_user, _ = create_user_and_project(add_kiosk_permission=True)
        fixed_now = datetime(2026, 12, 20, 18, 20, tzinfo=UTC)  # 1:20 PM EST
        active_res = Reservation.objects.create(
            user=self.user,
            creator=self.user,
            tool=self.tool,
            project=self.project,
            start=localize(datetime(2026, 12, 20, 13, 5)),
            end=localize(datetime(2026, 12, 20, 14, 0)),
            short_notice=False,
        )

        self.login_as(kiosk_user)
        with mock.patch.object(timezone, "now", return_value=fixed_now):
            response = self.client.post(
                reverse(
                    "kiosk_tool_reservation",
                    kwargs={"tool_id": self.tool.id, "user_id": self.user.id, "back": "back_to_start"},
                ),
                {"project_id": self.project.id},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["date"], date(2026, 12, 20))
        self.assertIn(active_res, response.context["tool_reservation_times"])
        self.assertContains(response, f"[{wall_clock_ms(datetime(2026, 12, 20, 13, 5))}, ")
