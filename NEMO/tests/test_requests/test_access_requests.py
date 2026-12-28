from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from NEMO.models import Area, PhysicalAccessLevel, TemporaryPhysicalAccessRequest, User
from NEMO.tests.test_utilities import NEMOTestCaseMixin


class AccessRequestVisibilityTestCase(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        self.creator = User.objects.create(username="creator")
        self.buddy = User.objects.create(username="buddy")
        self.reviewer = User.objects.create(username="reviewer")
        self.other_reviewer = User.objects.create(username="other_reviewer")
        self.manager = User.objects.create(username="manager", is_facility_manager=True)
        self.staff = User.objects.create(username="staff", is_staff=True)
        self.outsider = User.objects.create(username="outsider")
        area = Area.objects.create(name="Restricted area", facility_managers_can_review_access_requests=False)
        area.access_request_reviewers.add(self.reviewer)
        other_area = Area.objects.create(name="Other area")
        other_area.access_request_reviewers.add(self.other_reviewer)
        level = PhysicalAccessLevel.objects.create(
            name="Access", area=area, schedule=PhysicalAccessLevel.Schedule.ALWAYS, allow_user_request=True
        )
        self.access_request = TemporaryPhysicalAccessRequest.objects.create(
            creator=self.creator,
            physical_access_level=level,
            start_time=timezone.now() + timedelta(days=1),
            end_time=timezone.now() + timedelta(days=2),
            description="Sensitive request details",
        )
        self.access_request.other_users.add(self.buddy)
        self.url = reverse("edit_access_request", args=[self.access_request.pk])

    def test_edit_form_visibility_matches_list(self):
        for user, allowed in (
            (self.creator, True),
            (self.buddy, True),
            (self.reviewer, True),
            (self.staff, True),
            (self.outsider, False),
            (self.other_reviewer, False),
            (self.manager, False),
        ):
            with self.subTest(user=user.username):
                self.login_as(user)
                response = self.client.get(self.url)
                self.assertEqual(response.status_code, 200 if allowed else 404)
                if allowed:
                    self.assertContains(response, "Sensitive request details")
                else:
                    self.assertNotContains(response, "Sensitive request details", status_code=404)

    def test_deleted_and_missing_requests_are_not_visible(self):
        self.login_as(self.creator)
        self.access_request.deleted = True
        self.access_request.save()
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.get(reverse("edit_access_request", args=[999999])).status_code, 404)

    def test_create_form_remains_available(self):
        self.login_as(self.outsider)
        self.assertEqual(self.client.get(reverse("create_access_request")).status_code, 200)

    def test_post_does_not_expose_request_or_grant_buddy_editing(self):
        self.login_as(self.outsider)
        self.assertEqual(self.client.post(self.url, {}).status_code, 404)
        self.login_as(self.buddy)
        response = self.client.post(self.url, {})
        self.assertContains(response, "You are not allowed to edit this request.")
        self.access_request.refresh_from_db()
        self.assertEqual(self.access_request.description, "Sensitive request details")
