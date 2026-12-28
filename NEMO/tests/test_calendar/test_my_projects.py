import json
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from NEMO.models import Account, Area, AreaAccessRecord, Project, Reservation, Tool, UsageEvent, User
from NEMO.tests.test_utilities import NEMOTestCaseMixin
from NEMO.views.customization import (
    ApplicationCustomization,
    CalendarCustomization,
    CustomizationBase,
    ProjectsAccountsCustomization,
)


class MyProjectsCalendarTestCase(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        CustomizationBase.invalidate_cache()
        self.manager = User.objects.create(username="manager", first_name="Project", last_name="Manager")
        self.member = User.objects.create(username="member", first_name="Project", last_name="Member")
        self.account_manager = User.objects.create(username="account_manager")
        self.tool = Tool.objects.create(name="Test tool", _category="Test")
        self.area = Area.objects.create(name="Test area", requires_reservation=True)
        self.account = Account.objects.create(name="Managed account")
        self.managed = Project.objects.create(name="Managed project", account=self.account)
        self.other = Project.objects.create(name="Other project", account=Account.objects.create(name="Other account"))
        self.manager.managed_projects.add(self.managed)
        self.account_manager.managed_accounts.add(self.account)
        # The member belongs to both projects, but only one of them is managed by the manager
        self.member.projects.add(self.managed, self.other)
        self.noon = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)

    def reserve(self, project, **kwargs):
        kwargs = kwargs or {"tool": self.tool}
        return Reservation.objects.create(
            user=self.member,
            creator=self.member,
            project=project,
            start=self.noon,
            end=self.noon + timedelta(hours=1),
            short_notice=False,
            **kwargs,
        )

    def feed(self, event_type="reservations", **params):
        data = {
            "start": (self.noon - timedelta(days=1)).strftime("%Y-%m-%d"),
            "end": (self.noon + timedelta(days=1)).strftime("%Y-%m-%d"),
            "event_type": event_type,
            "my_projects": "true",
            **params,
        }
        response = self.client.get(reverse("event_feed"), data)
        self.assertEqual(response.status_code, 200)
        return json.loads(response.content)

    def create_use(self):
        times = {"start": self.noon, "end": self.noon + timedelta(hours=1)}
        for project in (self.managed, self.other):
            UsageEvent.objects.create(user=self.member, operator=self.member, tool=self.tool, project=project, **times)
            AreaAccessRecord.objects.create(customer=self.member, area=self.area, project=project, **times)
            self.reserve(project, tool=self.tool, missed=True)

    def test_only_reservations_booked_against_managed_projects(self):
        tool_reservation = self.reserve(self.managed)
        area_reservation = self.reserve(self.managed, area=self.area)
        self.reserve(self.other)
        self.reserve(None)
        self.reserve(self.managed, tool=self.tool, cancelled=True)
        expected_ids = {f"Reservation {tool_reservation.id}", f"Reservation {area_reservation.id}"}
        for user in (self.manager, self.account_manager):
            with self.subTest(user=user.username):
                self.login_as(user)
                events = self.feed()
                self.assertEqual({event["id"] for event in events}, expected_ids)
                for event in events:
                    self.assertIn(self.member.username, event["title"])
                    self.assertIn(self.managed.get_display(), event["title"])
                    self.assertNotIn("editable", event)

    def test_non_manager_gets_nothing(self):
        self.reserve(self.managed)
        self.create_use()
        self.login_as(self.member)
        self.assertEqual(self.feed("reservations and use"), [])

    def test_use_is_limited_to_managed_projects(self):
        self.create_use()
        # Managers can see project information for their own projects, even when it is hidden from other users
        ProjectsAccountsCustomization.set("project_hide_project_info", "enabled")
        self.login_as(self.manager)
        event_type = f"{ApplicationCustomization.get('facility_name').lower()} use"
        # Other parameters cannot be used to widen the results
        for params in ({}, {"all_tools": "true"}, {"all_areastools": "true"}, {"personal_schedule": "true"}):
            with self.subTest(params=params):
                events = self.feed(event_type, **params)
                self.assertEqual(len(events), 3)
                for event in events:
                    self.assertNotIn(self.other.name, event["title"] + event["tooltip"])
                    self.assertIn(self.managed.name, event["tooltip"])

    def test_link_visibility(self):
        link = 'id="extra-links-my-projects"'
        self.login_as(self.manager)
        self.assertNotContains(self.client.get(reverse("calendar")), link)
        CalendarCustomization.set("calendar_my_projects", "enabled")
        self.assertContains(self.client.get(reverse("calendar")), link)
        self.login_as(self.member)
        self.assertNotContains(self.client.get(reverse("calendar")), link)

    def test_customization_form_saves_option(self):
        self.login_as(User.objects.create(username="admin", is_superuser=True, is_staff=True))
        self.assertContains(self.client.get(reverse("customization", args=["calendar"])), 'name="calendar_my_projects"')
        self.client.post(reverse("customize", args=["calendar"]), {"calendar_my_projects": "enabled"})
        self.assertTrue(CalendarCustomization.get_bool("calendar_my_projects"))
