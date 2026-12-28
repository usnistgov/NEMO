from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from NEMO.models import Area, Reservation, ScheduledOutage, Tool, UsageEvent
from NEMO.tests.test_utilities import NEMOTestCaseMixin, create_user_and_project


class JumbotronVisibilityTests(NEMOTestCaseMixin, TestCase):
    def test_tool_visibility_in_all_sections(self):
        user, project = create_user_and_project()
        staff, _ = create_user_and_project(is_staff=True)
        public = Tool.objects.create(name="Public tool", visible=Tool.Visibility.VISIBLE)
        hidden = Tool.objects.create(name="Hidden tool", visible=Tool.Visibility.HIDDEN)
        assigned = Tool.objects.create(name="Assigned tool", visible=Tool.Visibility.STAFF_ONLY)
        other = Tool.objects.create(name="Other staff tool", visible=Tool.Visibility.STAFF_ONLY)
        alternate = Tool.objects.create(name="Alternate tool", parent_tool=public, visible=Tool.Visibility.HIDDEN)
        assigned._staff.add(user)
        area = Area.objects.create(name="Test area")
        now = timezone.now()
        for index, tool in enumerate((hidden, public, assigned, other, alternate)):
            UsageEvent.objects.create(user=user, operator=user, project=project, tool=tool)
            Reservation.objects.create(
                user=user,
                creator=user,
                tool=tool,
                short_notice=False,
                start=now + timedelta(minutes=index + 1),
                end=now + timedelta(hours=2),
            )
            ScheduledOutage.objects.create(
                creator=user,
                tool=tool,
                title=f"Outage {tool.name}",
                start=now,
                end=now + timedelta(hours=1),
            )
        Reservation.objects.create(
            user=user,
            creator=user,
            area=area,
            short_notice=False,
            start=now + timedelta(minutes=10),
            end=now + timedelta(hours=2),
        )
        ScheduledOutage.objects.create(
            creator=user,
            area=area,
            title="Area outage",
            start=now,
            end=now + timedelta(hours=1),
        )

        for viewer in (user, staff):
            self.login_as(viewer)
            response = self.client.get(reverse("jumbotron_content"), {"reservations": 10, "scheduled_outages": "true"})
            self.assertEqual(response.status_code, 200)
            expected = [public, alternate]
            self.assertCountEqual([event.tool for event in response.context["usage_events"]], expected)
            self.assertCountEqual([r.tool for r in response.context["reservations"] if r.tool], expected)
            self.assertCountEqual([o.tool for o in response.context["scheduled_outages"] if o.tool], expected)
            self.assertIn(area, [r.area for r in response.context["reservations"]])
            self.assertIn("Area outage", [o.title for o in response.context["scheduled_outages"]])

        self.login_as(user)
        response = self.client.get(reverse("jumbotron_content"), {"reservations": 1})
        self.assertEqual(response.context["reservations"][0].tool, public)
