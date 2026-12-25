from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from NEMO.models import (
    AdjustmentRequest,
    Area,
    Notification,
    PhysicalAccessLevel,
    RequestStatus,
    TemporaryPhysicalAccessRequest,
    Tool,
    User,
)
from NEMO.tests.test_utilities import NEMOTestCaseMixin
from NEMO.views.adjustment_requests import for_reviewer
from NEMO.views.customization import AdjustmentRequestsCustomization
from NEMO.views.notifications import create_adjustment_request_notification


class RequestReviewersTestCase(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        self.creator = User.objects.create(username="creator")
        self.reviewer = User.objects.create(username="reviewer")
        self.manager = User.objects.create(username="manager", is_facility_manager=True)
        User.objects.create(username="inactive_manager", is_facility_manager=True, is_active=False)
        self.tool = Tool.objects.create(name="tool")
        self.child_tool = Tool.objects.create(name="child tool", parent_tool=self.tool)
        self.area = Area.objects.create(name="area")

    def adjustment_request(self, **kwargs) -> AdjustmentRequest:
        # Using bulk create since saving would set the tool/area from the charge
        now = timezone.now()
        AdjustmentRequest.objects.bulk_create(
            [
                AdjustmentRequest(
                    creator=self.creator,
                    last_updated_by=self.creator,
                    creation_time=now,
                    last_updated=now,
                    description="test",
                    **kwargs,
                )
            ]
        )
        return AdjustmentRequest.objects.latest("id")

    def assert_adjustment_reviewers(self, adjustment_request, expected):
        self.assertCountEqual(adjustment_request.reviewers(), expected)
        # Reviewers only see the requests they can review, facility managers always see all of them
        for user in User.objects.filter(is_active=True, pk__in=[self.reviewer.pk, self.manager.pk]):
            visible = for_reviewer(AdjustmentRequest.objects.filter(pk=adjustment_request.pk), user).exists()
            self.assertEqual(visible, user in expected or user.is_facility_manager, user.username)

    def check_all_cases(self, check, reviewers, set_included):
        """Go through all the combinations of reviewers and facility managers being included or not"""
        set_included(True)
        check([self.manager])
        reviewers.add(self.reviewer)
        check([self.manager, self.reviewer])
        set_included(False)
        check([self.reviewer])
        # Only inactive reviewers left, back to facility managers
        User.objects.filter(pk=self.reviewer.pk).update(is_active=False)
        check([self.manager])
        reviewers.clear()
        check([self.manager])

    def test_tool_adjustment_requests(self):
        for tool in (self.tool, self.child_tool):
            with self.subTest(tool=tool.name):
                User.objects.filter(pk=self.reviewer.pk).update(is_active=True)
                pk = self.adjustment_request(item_tool=tool).pk
                self.check_all_cases(
                    lambda expected: self.assert_adjustment_reviewers(AdjustmentRequest.objects.get(pk=pk), expected),
                    self.tool._adjustment_request_reviewers,
                    lambda value: Tool.objects.filter(pk=self.tool.pk).update(
                        _facility_managers_can_review_adjustment_requests=value
                    ),
                )

    def test_area_adjustment_requests(self):
        pk = self.adjustment_request(item_area=self.area).pk
        self.check_all_cases(
            lambda expected: self.assert_adjustment_reviewers(AdjustmentRequest.objects.get(pk=pk), expected),
            self.area.adjustment_request_reviewers,
            lambda value: Area.objects.filter(pk=self.area.pk).update(
                facility_managers_can_review_adjustment_requests=value
            ),
        )

    def test_adjustment_request_without_tool_or_area(self):
        self.assert_adjustment_reviewers(self.adjustment_request(), [self.manager])

    def test_facility_manager_sees_requests_without_reviewing(self):
        AdjustmentRequestsCustomization.set("adjustment_requests_enabled", "enabled")
        self.tool._adjustment_request_reviewers.add(self.reviewer)
        Tool.objects.update(_facility_managers_can_review_adjustment_requests=False)
        adjustment_request = self.adjustment_request(item_tool=self.tool)
        list_url = reverse("adjustment_requests", args=[RequestStatus.PENDING])
        edit_url = reverse("edit_adjustment_request", args=[adjustment_request.id])
        reply_url = reverse("adjustment_request_reply", args=[adjustment_request.id])
        for user, can_review in ((self.reviewer, True), (self.manager, False)):
            with self.subTest(user=user.username):
                self.login_as(user)
                response = self.client.get(list_url)
                self.assertIn(adjustment_request, response.context["page"])
                (self.assertContains if can_review else self.assertNotContains)(response, edit_url)
                (self.assertContains if can_review else self.assertNotContains)(response, reply_url)
                self.assertEqual(self.client.get(edit_url).status_code, 200 if can_review else 400)
        create_adjustment_request_notification(adjustment_request)
        self.assertTrue(Notification.objects.filter(user=self.reviewer).exists())
        self.assertFalse(Notification.objects.filter(user=self.manager).exists())

    def test_access_requests(self):
        level = PhysicalAccessLevel.objects.create(
            name="Access", area=self.area, schedule=PhysicalAccessLevel.Schedule.ALWAYS, allow_user_request=True
        )
        pk = TemporaryPhysicalAccessRequest.objects.create(
            creator=self.creator,
            physical_access_level=level,
            start_time=timezone.now() + timedelta(days=1),
            end_time=timezone.now() + timedelta(days=2),
        ).pk
        self.check_all_cases(
            lambda expected: self.assertCountEqual(
                TemporaryPhysicalAccessRequest.objects.get(pk=pk).reviewers(), expected
            ),
            self.area.access_request_reviewers,
            lambda value: Area.objects.filter(pk=self.area.pk).update(
                facility_managers_can_review_access_requests=value
            ),
        )
