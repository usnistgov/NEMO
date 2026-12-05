from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from NEMO.models import Comment, Customization, Tool, User
from NEMO.tests.test_utilities import NEMOTestCaseMixin
from NEMO.views.customization import CustomizationBase


class CalendarPinnedCommentVisibilityTestCase(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        CustomizationBase.invalidate_cache()
        self.addCleanup(CustomizationBase.invalidate_cache)
        Customization.objects.update_or_create(
            name="calendar_status_bar_show_tool_pinned_comments", defaults={"value": "enabled"}
        )
        self.tool = Tool.objects.create(name="Calendar tool")
        self.viewer = User.objects.create(username="calendar_viewer")
        self.tool_staff = User.objects.create(username="calendar_tool_staff")
        self.other_staff = User.objects.create(username="other_tool_staff")
        self.global_staff = User.objects.create(username="calendar_global_staff", is_staff=True)
        self.tool._staff.add(self.tool_staff)
        other_tool = Tool.objects.create(name="Other tool")
        other_tool._staff.add(self.other_staff)
        for content, options in (
            ("public pinned marker", {}),
            ("staff pinned secret", {"staff_only": True}),
            ("hidden pinned marker", {"visible": False}),
            ("expired pinned marker", {"expiration_date": timezone.now() - timedelta(days=1)}),
            ("unpinned marker", {"pinned": False}),
        ):
            Comment.objects.create(tool=self.tool, author=self.viewer, content=content, **({"pinned": True} | options))
        self.url = reverse("tool_calendar_info", kwargs={"tool_id": self.tool.id})

    def test_pinned_comment_visibility_depends_on_staff_for_selected_tool(self):
        for actor, can_see_private in (
            (self.viewer, False),
            (self.other_staff, False),
            (self.tool_staff, True),
            (self.global_staff, True),
        ):
            with self.subTest(actor=actor.username):
                self.login_as(actor)
                response = self.client.get(self.url)
                self.assertContains(response, "public pinned marker")
                if can_see_private:
                    self.assertContains(response, "staff pinned secret")
                else:
                    self.assertNotContains(response, "staff pinned secret")
                for content in ("hidden pinned marker", "expired pinned marker", "unpinned marker"):
                    self.assertNotContains(response, content)

    def test_disabled_pinned_comments_are_hidden_even_from_staff(self):
        Customization.objects.update_or_create(
            name="calendar_status_bar_show_tool_pinned_comments", defaults={"value": ""}
        )
        CustomizationBase.invalidate_cache()
        self.login_as(self.global_staff)
        response = self.client.get(self.url)
        self.assertNotContains(response, "public pinned marker")
        self.assertNotContains(response, "staff pinned secret")
