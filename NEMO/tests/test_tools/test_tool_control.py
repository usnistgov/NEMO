import csv
import json
from datetime import timedelta
from io import StringIO
from unittest.mock import Mock, patch

from django.http import HttpResponse
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from NEMO.exceptions import RequiredUnansweredQuestionsException
from NEMO.models import Account, Area, AreaAccessRecord, Customization, Project, StaffCharge, Tool, UsageEvent, User
from NEMO.tests.test_utilities import NEMOTestCaseMixin
from NEMO.utilities import BasicDisplayTable
from NEMO.views.customization import CustomizationBase
from NEMO.views.tool_control import format_usage_data


class ToolControlTestCase(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        self.account = Account.objects.create(name="Test Account")
        self.project = Project.objects.create(name="Test Project", account=self.account)

        # Simple tool without area access requirement
        self.tool = Tool.objects.create(name="Test Tool", _operational=True, _category="Test")

        # Staff user (acts as operator in staff scenarios)
        self.staff = User.objects.create(
            username="staff_user",
            first_name="Staff",
            last_name="User",
            is_staff=True,
            training_required=False,
        )
        self.staff.projects.add(self.project)

        # Regular user (the one being used for in staff scenarios)
        self.user = User.objects.create(
            username="regular_user",
            first_name="Regular",
            last_name="User",
            training_required=False,
        )
        self.user.projects.add(self.project)
        self.user.qualifications.add(self.tool)

    def _enable_tool_url(self, tool, user, project, staff_charge):
        return reverse(
            "enable_tool",
            kwargs={
                "tool_id": tool.id,
                "user_id": user.id,
                "project_id": project.id,
                "staff_charge": "true" if staff_charge else "false",
            },
        )

    def _enable_tool_with_area(self):
        """Create a tool that requires area access, used for area-time tests."""
        area = Area.objects.create(name="Test Area")
        tool = Tool.objects.create(name="Area Tool", _operational=True, _requires_area_access=area)
        Customization.objects.update_or_create(
            name="tool_control_use_for_other_remote_area_access_automatically_enabled",
            defaults={"value": "enabled"},
        )
        CustomizationBase.invalidate_cache()
        return tool, area

    def _disable_tool_with_unanswered_questions(self, actor, event_user, operator, extra_post=None):
        usage_event = UsageEvent.objects.create(
            user=event_user,
            operator=operator,
            project=self.project,
            tool=self.tool,
            start=timezone.now() - timedelta(hours=1),
        )
        self.login_as(actor)

        dynamic_forms = Mock()
        dynamic_forms.extract.side_effect = RequiredUnansweredQuestionsException("incomplete", [])
        with (
            patch("NEMO.views.tool_control.policy.check_to_disable_tool", return_value=HttpResponse()),
            patch("NEMO.views.tool_control.shorten_reservation"),
            patch("NEMO.views.tool_control.Tool.get_usage_questions", return_value=dynamic_forms),
            patch("NEMO.views.tool_control.email_managers_required_questions_disable_tool") as send_email,
        ):
            response = self.client.post(reverse("disable_tool", kwargs={"tool_id": self.tool.id}), extra_post or {})
        return response, send_email, usage_event

    # --- Scenario 1: User using tool for their own project ---

    def test_user_self_usage(self):
        """User uses the tool for their own project (no staff charge, no remote work, no training)."""
        self.login_as(self.user)
        response = self.client.post(self._enable_tool_url(self.tool, self.user, self.project, False), follow=True)
        self.assertEqual(response.status_code, 200, response.content.decode())

        event = UsageEvent.objects.get(tool=self.tool)
        self.assertEqual(event.user, self.user)
        self.assertEqual(event.operator, self.user)
        self.assertEqual(event.project, self.project)
        self.assertIsNone(event.staff_charge)
        self.assertFalse(event.remote_work)
        self.assertFalse(event.training)
        self.assertIsNone(event.end)

    def test_user_charge_staff_time(self):
        """User uses the tool for staff charge"""
        self.login_as(self.user)
        response = self.client.post(self._enable_tool_url(self.tool, self.user, self.project, True), follow=True)
        self.assertEqual(response.status_code, 400, response.content.decode())

    def test_user_cannot_disable_with_unanswered_required_questions(self):
        response, send_email, usage_event = self._disable_tool_with_unanswered_questions(
            self.user, self.user, self.user
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(send_email.called)
        usage_event.refresh_from_db()
        self.assertIsNone(usage_event.end)

    def test_third_party_disable_notifies(self):
        response, send_email, usage_event = self._disable_tool_with_unanswered_questions(
            self.staff, self.user, self.user
        )

        self.assertEqual(response.status_code, 200, response.content.decode())
        send_email.assert_called_once()
        usage_event.refresh_from_db()
        self.assertEqual(usage_event.run_data, "incomplete")

    def test_configuration_agenda_disable_does_not_notify(self):
        response, send_email, usage_event = self._disable_tool_with_unanswered_questions(
            self.staff,
            self.user,
            self.user,
            extra_post={"skip_usage_questions": "true"},
        )

        self.assertEqual(response.status_code, 200, response.content.decode())
        self.assertFalse(send_email.called)
        usage_event.refresh_from_db()
        self.assertEqual(usage_event.run_data, "incomplete")

    # --- Scenario 2: Staff using tool for someone else (no charges) ---

    def test_staff_use_for_other_no_charge(self):
        """Staff uses the tool on behalf of another user with no staff charge or remote work."""
        self.login_as(self.staff)
        response = self.client.post(self._enable_tool_url(self.tool, self.user, self.project, False), follow=True)
        self.assertEqual(response.status_code, 200, response.content.decode())

        event = UsageEvent.objects.get(tool=self.tool)
        self.assertEqual(event.user, self.user)
        self.assertEqual(event.operator, self.staff)
        self.assertEqual(event.project, self.project)
        self.assertIsNone(event.staff_charge)
        self.assertFalse(event.remote_work)
        self.assertFalse(event.training)
        self.assertEqual(StaffCharge.objects.count(), 0)

    # --- Scenario 3: Staff using tool for someone else + charge staff time ---

    def test_staff_use_for_other_with_staff_charge(self):
        """Staff uses the tool on behalf of another user and charges staff time."""
        self.login_as(self.staff)
        response = self.client.post(self._enable_tool_url(self.tool, self.user, self.project, True), follow=True)
        self.assertEqual(response.status_code, 200, response.content.decode())

        event = UsageEvent.objects.get(tool=self.tool)
        self.assertEqual(event.user, self.user)
        self.assertEqual(event.operator, self.staff)
        self.assertIsNotNone(event.staff_charge)
        self.assertFalse(event.remote_work)
        self.assertFalse(event.training)

        staff_charge = StaffCharge.objects.get(staff_member=self.staff)
        self.assertEqual(staff_charge.customer, self.user)
        self.assertEqual(staff_charge.project, self.project)
        self.assertIsNone(staff_charge.end)
        self.assertEqual(AreaAccessRecord.objects.count(), 0)

    # --- Scenario 4: Staff using tool for someone else + charge staff time + area time ---

    def test_staff_use_for_other_with_staff_charge_and_area_time(self):
        """Staff uses the tool on behalf of another user, charges staff time, and area access is auto-created."""
        tool, area = self._enable_tool_with_area()
        self.login_as(self.staff)
        response = self.client.post(self._enable_tool_url(tool, self.user, self.project, True), follow=True)
        self.assertEqual(response.status_code, 200, response.content.decode())

        event = UsageEvent.objects.get(tool=tool)
        self.assertIsNotNone(event.staff_charge)
        self.assertFalse(event.remote_work)
        self.assertFalse(event.training)

        staff_charge = event.staff_charge
        self.assertEqual(staff_charge.customer, self.user)
        self.assertEqual(staff_charge.project, self.project)

        area_record = AreaAccessRecord.objects.get(staff_charge=staff_charge)
        self.assertEqual(area_record.area, area)
        self.assertEqual(area_record.customer, self.user)
        self.assertEqual(area_record.project, self.project)
        self.assertIsNone(area_record.end)

    def test_staff_use_for_other_with_staff_charge_and_area_time_user_already_in_area(self):
        """Staff uses the tool on behalf of another user who is already in the area: ignore area access time."""
        tool, area = self._enable_tool_with_area()
        user_area_record = AreaAccessRecord.objects.create(customer=self.user, area=area, project=self.project)
        self.login_as(self.staff)
        response = self.client.post(self._enable_tool_url(tool, self.user, self.project, True), follow=True)
        self.assertEqual(response.status_code, 200, response.content.decode())

        event = UsageEvent.objects.get(tool=tool)
        self.assertIsNotNone(event.staff_charge)
        self.assertFalse(event.remote_work)
        self.assertFalse(event.training)

        staff_charge = event.staff_charge
        self.assertEqual(staff_charge.customer, self.user)
        self.assertEqual(staff_charge.project, self.project)

        # No new area access record created for the staff charge
        self.assertFalse(AreaAccessRecord.objects.filter(staff_charge=staff_charge).exists())
        self.assertEqual(AreaAccessRecord.objects.count(), 1)
        self.assertEqual(AreaAccessRecord.objects.first(), user_area_record)

    # --- Scenario 5: Staff using tool for a remote project (no staff charge) ---

    def test_remote_project_no_staff_charge(self):
        """Staff uses the tool for a remote project with no staff charge."""
        self.login_as(self.staff)
        response = self.client.post(
            self._enable_tool_url(self.tool, self.user, self.project, False),
            {"remote_work": "true"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200, response.content.decode())

        event = UsageEvent.objects.get(tool=self.tool)
        self.assertEqual(event.user, self.user)
        self.assertEqual(event.operator, self.staff)
        self.assertTrue(event.remote_work)
        self.assertIsNone(event.staff_charge)
        self.assertFalse(event.training)
        self.assertEqual(StaffCharge.objects.count(), 0)

    # --- Scenario 6: Staff using tool for a remote project + charge staff time ---

    def test_remote_project_with_staff_charge(self):
        """Staff uses the tool for a remote project and charges staff time."""
        self.login_as(self.staff)
        response = self.client.post(
            self._enable_tool_url(self.tool, self.user, self.project, True),
            {"remote_work": "true"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200, response.content.decode())

        event = UsageEvent.objects.get(tool=self.tool)
        self.assertTrue(event.remote_work)
        self.assertIsNotNone(event.staff_charge)
        self.assertFalse(event.training)

        staff_charge = event.staff_charge
        self.assertEqual(staff_charge.customer, self.user)
        self.assertEqual(staff_charge.project, self.project)
        self.assertEqual(AreaAccessRecord.objects.count(), 0)

    # --- Scenario 7: Staff using tool for a remote project + charge staff time + area time ---

    def test_remote_project_with_staff_charge_and_area_time(self):
        """Staff uses the tool for a remote project, charges staff time, and area access is auto-created."""
        tool, area = self._enable_tool_with_area()
        self.login_as(self.staff)
        response = self.client.post(
            self._enable_tool_url(tool, self.user, self.project, True),
            {"remote_work": "true"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200, response.content.decode())

        event = UsageEvent.objects.get(tool=tool)
        self.assertTrue(event.remote_work)
        self.assertIsNotNone(event.staff_charge)
        self.assertFalse(event.training)

        staff_charge = event.staff_charge
        area_record = AreaAccessRecord.objects.get(staff_charge=staff_charge)
        self.assertEqual(area_record.area, area)
        self.assertEqual(area_record.customer, self.user)
        self.assertEqual(area_record.project, self.project)
        self.assertIsNone(area_record.end)

    def test_remote_project_with_staff_charge_and_area_time_user_already_in_area(self):
        """Staff uses the tool for a remote project when user is already in the area: ignore area access time."""
        tool, area = self._enable_tool_with_area()
        user_area_record = AreaAccessRecord.objects.create(customer=self.user, area=area, project=self.project)
        self.login_as(self.staff)
        response = self.client.post(
            self._enable_tool_url(tool, self.user, self.project, True),
            {"remote_work": "true"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200, response.content.decode())

        event = UsageEvent.objects.get(tool=tool)
        self.assertTrue(event.remote_work)
        self.assertIsNotNone(event.staff_charge)
        self.assertFalse(event.training)

        staff_charge = event.staff_charge
        self.assertEqual(staff_charge.customer, self.user)
        self.assertEqual(staff_charge.project, self.project)

        # No new area access record created for the staff charge
        self.assertFalse(AreaAccessRecord.objects.filter(staff_charge=staff_charge).exists())
        self.assertEqual(AreaAccessRecord.objects.count(), 1)
        self.assertEqual(AreaAccessRecord.objects.first(), user_area_record)

    # --- Scenario 8: Staff member uses tool for their own training ---

    def test_training_for_self(self):
        """Staff member uses the tool to train themselves (operator == user, training flag set)."""
        self.login_as(self.staff)
        response = self.client.post(
            self._enable_tool_url(self.tool, self.staff, self.project, False),
            {"training": "true"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200, response.content.decode())

        event = UsageEvent.objects.get(tool=self.tool)
        self.assertEqual(event.user, self.staff)
        self.assertEqual(event.operator, self.staff)
        self.assertTrue(event.training)
        self.assertIsNone(event.staff_charge)
        self.assertFalse(event.remote_work)

    # --- Scenario 9: Staff member uses tool to train another user ---

    def test_training_for_other(self):
        """Staff member uses the tool to train another user."""
        self.login_as(self.staff)
        response = self.client.post(
            self._enable_tool_url(self.tool, self.user, self.project, False),
            {"training": "true"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200, response.content.decode())

        event = UsageEvent.objects.get(tool=self.tool)
        self.assertEqual(event.user, self.user)
        self.assertEqual(event.operator, self.staff)
        self.assertTrue(event.training)
        self.assertIsNone(event.staff_charge)
        self.assertFalse(event.remote_work)

    def test_usage_data_history(self):
        """Test usage data history view with project info and csv export."""
        self.login_as(self.user)
        now = timezone.now()
        for i in range(10):
            UsageEvent.objects.create(
                user=self.user,
                operator=self.staff,
                project=self.project,
                tool=self.tool,
                start=now - timedelta(hours=i + 1),
                end=now - timedelta(hours=i),
            )
        url = reverse("usage_data_history", kwargs={"tool_id": self.tool.id})
        response = self.client.post(url, {"show_project_info": "true"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.project.name)
        self.assertContains(response, self.user.first_name)
        self.assertContains(response, self.staff.first_name)

        # Test CSV export
        csv_response = self.client.post(url, {"csv": "all", "show_project_info": "true"})
        self.assertEqual(csv_response.status_code, 200)
        self.assertEqual(csv_response["Content-Type"], "text/csv")

    def test_format_usage_data_uses_shared_group_answers(self):
        now = timezone.now()
        usage_event = UsageEvent.objects.create(
            user=self.user,
            operator=self.staff,
            project=self.project,
            tool=self.tool,
            start=now - timedelta(hours=1),
            end=now,
        )
        run_data = json.dumps(
            {
                "items": {
                    "type": "group",
                    "title": "Items",
                    "questions": [{"name": "quantity", "title": "Quantity", "suffix": "kg"}],
                    "user_input": {"0": {"quantity": "2"}, "1": {"quantity": "3"}},
                },
                "tags": {"type": "checkbox", "title": "Tags", "suffix": "items", "user_input": ["one", "two"]},
                "private": {"type": "textbox", "title": "Private", "readonly": True, "user_input": "hidden"},
            }
        )

        table = BasicDisplayTable()
        format_usage_data(table, usage_event, run_data, "", "")

        self.assertIn(("quantity", "Quantity"), table.headers)
        self.assertIn(("tags", "Tags"), table.headers)
        self.assertNotIn(("private", "Private"), table.headers)
        self.assertEqual(table.rows[0]["quantity"], "3 kg")
        self.assertEqual(table.rows[-1]["quantity"], "2 kg")
        self.assertEqual(table.rows[-1]["tags"], "one, two items")
        self.assertNotIn("private", table.rows[-1])

        csv_table = BasicDisplayTable()
        format_usage_data(csv_table, usage_event, run_data, "", "all")
        self.assertEqual(csv_table.rows[0]["quantity"], "3")
        self.assertEqual(csv_table.rows[-1]["quantity"], "2")


class UsageDataHistoryPrivacyTestCase(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        self.addCleanup(CustomizationBase.invalidate_cache)
        CustomizationBase.invalidate_cache()
        account = Account.objects.create(name="Privacy Account")
        self.project = Project.objects.create(name="Private Project", account=account)
        self.tool = Tool.objects.create(name="History Tool", _category="category", _operational=True)
        self.viewer = User.objects.create(
            username="viewer", first_name="History", last_name="Viewer", training_required=False
        )
        self.owner = User.objects.create(username="owner", first_name="Event", last_name="Owner")
        self.staff = User.objects.create(
            username="history_staff", first_name="History", last_name="Staff", is_staff=True
        )
        now = timezone.now()
        UsageEvent.objects.create(
            user=self.owner,
            operator=self.staff,
            project=self.project,
            tool=self.tool,
            start=now - timedelta(hours=1),
            end=now,
            pre_run_data=json.dumps({"pre": {"title": "Pre answer", "type": "text", "user_input": "pre-secret"}}),
            run_data=json.dumps({"post": {"title": "Post answer", "type": "text", "user_input": "post-secret"}}),
        )
        self.url = reverse("usage_data_history", kwargs={"tool_id": self.tool.id})

    def set_privacy(self, history, project):
        for name, enabled in (
            ("tool_control_hide_data_history_users", history),
            ("project_hide_project_info", project),
        ):
            Customization.objects.update_or_create(name=name, defaults={"value": "enabled" if enabled else ""})
        CustomizationBase.invalidate_cache()

    def test_hidden_history_rejects_direct_posts_for_nonstaff(self):
        self.set_privacy(history=True, project=False)
        self.login_as(self.viewer)
        for export in (None, "all", "pre", "run"):
            with self.subTest(export=export):
                data = {"show_project_info": "true", "data_history_user_id": self.owner.id}
                if export:
                    data["csv"] = export
                response = self.client.post(self.url, data)
                self.assertEqual(response.status_code, 403)
                self.assertNotContains(response, "Event Owner", status_code=403)
                self.assertNotContains(response, "pre-secret", status_code=403)
                self.assertNotContains(response, "post-secret", status_code=403)

    def test_project_visibility_for_direct_posts_and_csv(self):
        for hidden, actor, visible in (
            (False, "viewer", True),
            (True, "viewer", False),
            (True, "staff", True),
        ):
            self.set_privacy(history=False, project=hidden)
            self.login_as(getattr(self, actor))
            for export in (None, "all", "pre", "run"):
                with self.subTest(hidden=hidden, actor=actor, export=export):
                    data = {"show_project_info": "true"}
                    if export:
                        data["csv"] = export
                    response = self.client.post(self.url, data)
                    self.assertEqual(response.status_code, 200)
                    content = response.content.decode()
                    self.assertIn("Event Owner", content)
                    if export:
                        rows = list(csv.reader(StringIO(content)))
                        self.assertEqual(len(rows), 2)
                        self.assertEqual("Project" in rows[0], visible)
                    self.assertEqual(self.project.name in content, visible)

    def test_staff_can_access_hidden_history_with_project_info(self):
        self.set_privacy(history=True, project=True)
        self.login_as(self.staff)
        for export in (None, "all", "pre", "run"):
            with self.subTest(export=export):
                data = {"show_project_info": "true"}
                if export:
                    data["csv"] = export
                response = self.client.post(self.url, data)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Event Owner")
                self.assertContains(response, self.project.name)
                if export:
                    rows = list(csv.reader(StringIO(response.content.decode())))
                    self.assertEqual(len(rows), 2)
                    self.assertIn("Project", rows[0])

    def test_tool_staff_without_global_staff_role_can_access_hidden_history_with_project_info(self):
        self.set_privacy(history=True, project=True)
        self.tool._staff.add(self.viewer)
        self.login_as(self.viewer)
        for export in (None, "all", "pre", "run"):
            with self.subTest(export=export):
                data = {"show_project_info": "true"}
                if export:
                    data["csv"] = export
                response = self.client.post(self.url, data)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Event Owner")
                self.assertContains(response, self.project.name)
                if export:
                    rows = list(csv.reader(StringIO(response.content.decode())))
                    self.assertEqual(len(rows), 2)
                    self.assertIn("Project", rows[0])

    def test_hidden_history_tab_is_visible_to_tool_staff_only(self):
        self.set_privacy(history=True, project=False)
        self.tool._staff.add(self.viewer)
        url = reverse("tool_status", kwargs={"tool_id": self.tool.id})

        self.login_as(self.viewer)
        response = self.client.get(url)
        self.assertContains(response, "Run Data History")

        self.login_as(self.owner)
        response = self.client.get(url)
        self.assertNotContains(response, "Run Data History")

    def test_project_info_is_omitted_when_not_requested(self):
        self.set_privacy(history=False, project=False)
        for actor in (self.viewer, self.staff):
            self.login_as(actor)
            for export in (None, "all", "pre", "run"):
                with self.subTest(actor=actor.username, export=export):
                    response = self.client.post(self.url, {"csv": export} if export else {})
                    self.assertContains(response, "Event Owner")
                    self.assertNotContains(response, self.project.name)
                    if export:
                        rows = list(csv.reader(StringIO(response.content.decode())))
                        self.assertNotIn("Project", rows[0])
