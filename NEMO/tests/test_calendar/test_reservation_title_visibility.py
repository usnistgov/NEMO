import json
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from NEMO.models import Area, Reservation, Tool, User
from NEMO.tests.test_utilities import NEMOTestCaseMixin
from NEMO.views.customization import CalendarCustomization, CustomizationBase


class ReservationTitleVisibilityTestCase(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        CustomizationBase.invalidate_cache()
        self.owner = User.objects.create(username="reservation_owner", first_name="Reservation", last_name="Owner")
        self.viewer = User.objects.create(username="viewer")
        self.staff = User.objects.create(username="tool_staff")
        self.tool = Tool.objects.create(name="Test tool")
        self.tool._staff.add(self.staff)
        self.area = Area.objects.create(name="Test area", requires_reservation=True)
        self.start = (timezone.localtime() + timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
        self.title = 'Experiment "A" <script>\nsecond line'
        self.reservations = {}
        for item_type, item in (("tool", self.tool), ("area", self.area)):
            self.reservations[item_type] = Reservation.objects.create(
                user=self.owner,
                creator=self.owner,
                start=self.start,
                end=self.start + timedelta(hours=1),
                short_notice=False,
                title=self.title,
                **{item_type: item},
            )

    def feed(self, **params):
        data = {
            "start": (self.start - timedelta(days=1)).strftime("%Y-%m-%d"),
            "end": (self.start + timedelta(days=1)).strftime("%Y-%m-%d"),
            "event_type": "reservations",
            **params,
        }
        response = self.client.get(reverse("event_feed"), data)
        self.assertEqual(response.status_code, 200)
        return json.loads(response.content)

    def test_individual_and_aggregate_feeds(self):
        self.login_as(self.viewer)
        self.assertFalse(CalendarCustomization.get_bool("calendar_show_reservation_titles"))
        for item_type, item in (("tool", self.tool), ("area", self.area)):
            with self.subTest(item_type=item_type):
                event = self.feed(item_type=item_type, item_id=item.id)[0]
                self.assertEqual(event["title"], str(self.owner))
                self.assertNotIn("editable", event)
        for param in ("all_tools", "all_areas", "all_areastools"):
            for event in self.feed(**{param: "true"}):
                self.assertNotIn(self.title, event["title"])
                self.assertIn(self.owner.username, event["title"])

        CalendarCustomization.set("calendar_show_reservation_titles", "enabled")
        for item_type, item in (("tool", self.tool), ("area", self.area)):
            with self.subTest(item_type=item_type):
                event = self.feed(item_type=item_type, item_id=item.id)[0]
                self.assertEqual(event["title"], f"{self.title} ({self.owner.username})")
                self.assertNotIn("editable", event)
        for param in ("all_tools", "all_areas", "all_areastools", "display_name"):
            for event in self.feed(**{param: "true"}):
                self.assertIn(self.title, event["title"])
                self.assertIn(self.owner.username, event["title"])

    def test_owner_staff_personal_schedule_and_blank_title(self):
        for actor in (self.owner, self.staff):
            self.login_as(actor)
            event = self.feed(item_type="tool", item_id=self.tool.id)[0]
            self.assertEqual(event["title"], self.title)
            self.assertTrue(event["editable"])
        self.login_as(self.owner)
        event = self.feed(personal_schedule="true")[0]
        self.assertIn(self.title, event["title"])
        CalendarCustomization.set("calendar_show_reservation_titles", "enabled")
        self.reservations["tool"].title = ""
        self.reservations["tool"].save(update_fields=["title"])
        self.login_as(self.viewer)
        self.assertEqual(self.feed(item_type="tool", item_id=self.tool.id)[0]["title"], str(self.owner))
        self.assertEqual(self.feed(all_tools="true")[0]["title"], f"{self.tool.name} ({self.owner.username})")

    def test_mobile_details_and_edit_permission(self):
        self.login_as(self.viewer)
        for item_type, item in (("tool", self.tool), ("area", self.area)):
            reservation = self.reservations[item_type]
            mobile_url = reverse(
                "view_calendar",
                kwargs={"item_type": item_type, "item_id": item.id, "date": self.start.strftime("%Y-%m-%d")},
            )
            details_url = reverse("reservation_details", args=[reservation.id])
            self.assertNotContains(self.client.get(mobile_url), "Experiment")
            self.assertNotContains(self.client.get(details_url), "Experiment")
        CalendarCustomization.set("calendar_show_reservation_titles", "enabled")
        for item_type, item in (("tool", self.tool), ("area", self.area)):
            reservation = self.reservations[item_type]
            mobile_url = reverse(
                "view_calendar",
                kwargs={"item_type": item_type, "item_id": item.id, "date": self.start.strftime("%Y-%m-%d")},
            )
            details_url = reverse("reservation_details", args=[reservation.id])
            response = self.client.get(mobile_url)
            self.assertContains(response, "Experiment &quot;A&quot; &lt;script&gt;")
            self.assertContains(response, self.owner.username)
            response = self.client.get(details_url)
            self.assertContains(response, "Experiment &quot;A&quot; &lt;script&gt;")
            self.assertNotContains(response, 'id="title"')
            response = self.client.post(reverse("set_reservation_title", args=[reservation.id]), {"title": "Changed"})
            self.assertEqual(response.status_code, 400)
            reservation.refresh_from_db()
            self.assertEqual(reservation.title, self.title)

    def test_customization_form_saves_option(self):
        admin = User.objects.create(username="admin", is_superuser=True, is_staff=True)
        self.login_as(admin)
        response = self.client.get(reverse("customization", args=["calendar"]))
        self.assertContains(response, 'name="calendar_show_reservation_titles"')
        self.client.post(reverse("customize", args=["calendar"]), {"calendar_show_reservation_titles": "enabled"})
        self.assertTrue(CalendarCustomization.get_bool("calendar_show_reservation_titles"))
        self.client.post(reverse("customize", args=["calendar"]), {})
        self.assertFalse(CalendarCustomization.get_bool("calendar_show_reservation_titles"))
