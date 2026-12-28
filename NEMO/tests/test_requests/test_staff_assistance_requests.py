from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from NEMO.models import Customization, StaffAssistanceRequest, User
from NEMO.tests.test_utilities import NEMOTestCaseMixin
from NEMO.views.customization import CustomizationBase


class StaffAssistanceReplyTests(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        Customization.objects.update_or_create(name="staff_assistance_requests_enabled", defaults={"value": "enabled"})
        CustomizationBase.invalidate_cache()
        self.creator = User.objects.create(username="creator", email="creator@example.com")
        self.other = User.objects.create(username="other", email="other@example.com")
        self.staff = User.objects.create(username="staff", email="staff@example.com", is_staff=True)
        self.assistance_request = StaffAssistanceRequest.objects.create(user=self.creator, description="Help")
        self.url = reverse("staff_assistance_request_reply", kwargs={"request_id": self.assistance_request.id})

    @patch("NEMO.views.staff_assistance_requests.create_request_message_notification")
    @patch("NEMO.views.staff_assistance_requests.send_reply_emails")
    def test_unrelated_user_cannot_reply(self, send_email, create_notification):
        self.login_as(self.other)
        response = self.client.post(self.url, {"reply_content": "Intrusion"})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.assistance_request.replies.exists())
        self.assertNotIn(self.other, self.assistance_request.creator_and_reply_users())
        send_email.assert_not_called()
        create_notification.assert_not_called()

    @patch("NEMO.views.staff_assistance_requests.create_request_message_notification")
    @patch("NEMO.views.staff_assistance_requests.send_reply_emails")
    def test_creator_and_staff_can_reply(self, send_email, create_notification):
        for user in (self.creator, self.staff):
            with self.subTest(user=user):
                self.login_as(user)
                response = self.client.post(self.url, {"reply_content": "Reply"})
                self.assertEqual(response.status_code, 302)
                self.assertTrue(self.assistance_request.replies.filter(author=user, content="Reply").exists())
        self.assertEqual(send_email.call_count, 2)
        self.assertEqual(create_notification.call_count, 2)
