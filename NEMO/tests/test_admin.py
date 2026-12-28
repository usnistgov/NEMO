from importlib import import_module

from django.apps import apps
from django.db import connection
from django.test import TestCase

from NEMO.models import Area, Tool, User
from NEMO.tests.test_utilities import create_user_and_project, NEMOTestCaseMixin


class TestAutocompleteViewWithFixedPermissions(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        self.user, project = create_user_and_project()

    def test_view_with_add_permission(self):
        self.login_as_user_with_permissions(["add_staffcharge"])
        response = self.client.get("/admin/autocomplete/?app_label=NEMO&model_name=staffcharge&field_name=customer")
        self.assertEqual(response.status_code, 200)

    def test_view_with_change_permission(self):
        self.login_as_user_with_permissions(["change_staffcharge"])
        response = self.client.get("/admin/autocomplete/?app_label=NEMO&model_name=staffcharge&field_name=customer")
        self.assertEqual(response.status_code, 200)

    def test_view_without_permissions(self):
        self.login_as_user_with_permissions(["view_staffcharge"])
        response = self.client.get("/admin/autocomplete/?app_label=NEMO&model_name=staffcharge&field_name=customer")
        self.assertEqual(
            response.status_code, 403, msg="View only permission should not allow displaying autocomplete results"
        )


class TestUserAdminRequestReviewer(NEMOTestCaseMixin, TestCase):
    tools_field = "adjustment_request_reviewer_on_tools"
    areas_field = "adjustment_request_reviewer_on_areas"
    access_areas_field = "access_request_reviewer_on_areas"

    def setUp(self):
        self.user, project = create_user_and_project()
        self.other_reviewer = User.objects.create(
            username="other_reviewer", first_name="Other", last_name="Reviewer", email="other@example.com"
        )
        self.admin_user = User.objects.create(
            username="admin_user", first_name="Admin", last_name="User", email="admin@example.com", is_superuser=True
        )
        self.tool_1 = Tool.objects.create(name="Tool 1")
        self.tool_2 = Tool.objects.create(name="Tool 2")
        self.area_1 = Area.objects.create(name="Area 1")
        self.area_2 = Area.objects.create(name="Area 2")
        self.tool_1._adjustment_request_reviewers.set([self.user, self.other_reviewer])
        self.area_1.adjustment_request_reviewers.set([self.user, self.other_reviewer])
        self.area_1.access_request_reviewers.set([self.user, self.other_reviewer])
        self.url = f"/admin/NEMO/user/{self.user.pk}/change/"
        self.client.force_login(self.admin_user)

    def submit_user_form(self, **changes):
        """Submit the detailed admin page as displayed, except for the given changes"""
        page = self.client.get(self.url)
        data = {}
        forms = [page.context["adminform"].form]
        forms.extend(inline.formset.management_form for inline in page.context["inline_admin_formsets"])
        for form in forms:
            for bound_field in form:
                # Admin related fields are wrapped, we need the actual widget
                widget = getattr(bound_field.field.widget, "widget", bound_field.field.widget)
                context = widget.get_context(bound_field.html_name, bound_field.value(), {})["widget"]
                for sub_widget in context.get("subwidgets") or [context]:
                    if sub_widget["attrs"].get("checked"):
                        data[sub_widget["name"]] = "on"
                    elif sub_widget["value"]:
                        data[sub_widget["name"]] = sub_widget["value"]
        # Leave out the blank document rows
        for name in [name for name in data if name.endswith("-TOTAL_FORMS")]:
            data[name] = data[name.replace("TOTAL", "INITIAL")]
        for name, value in changes.items():
            data[name] = [item.pk for item in value]
        response = self.client.post(self.url, data)
        errors = response.context["adminform"].form.errors if response.context else None
        self.assertEqual(response.status_code, 302, errors)

    def test_fields_displayed_with_current_values(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        form = response.context["adminform"].form
        self.assertCountEqual(form[self.tools_field].initial, [self.tool_1])
        self.assertCountEqual(form[self.areas_field].initial, [self.area_1])
        self.assertCountEqual(form[self.access_areas_field].initial, [self.area_1])
        self.assertContains(response, f'name="{self.tools_field}"')
        self.assertContains(response, f'name="{self.areas_field}"')
        self.assertContains(response, f'name="{self.access_areas_field}"')

    def test_add_and_remove_tools(self):
        self.submit_user_form(**{self.tools_field: [self.tool_1, self.tool_2]})
        self.assertCountEqual(self.user.adjustment_request_reviewer_on_tools.all(), [self.tool_1, self.tool_2])
        self.submit_user_form(**{self.tools_field: []})
        self.assertFalse(self.user.adjustment_request_reviewer_on_tools.exists())
        # Other reviewers and areas are not affected
        self.assertCountEqual(self.tool_1.adjustment_request_reviewers.all(), [self.other_reviewer])
        self.assertCountEqual(self.user.adjustment_request_reviewer_on_areas.all(), [self.area_1])

    def test_add_and_remove_areas(self):
        self.submit_user_form(**{self.areas_field: [self.area_1, self.area_2]})
        self.assertCountEqual(self.user.adjustment_request_reviewer_on_areas.all(), [self.area_1, self.area_2])
        self.submit_user_form(**{self.areas_field: []})
        self.assertFalse(self.user.adjustment_request_reviewer_on_areas.exists())
        # Other reviewers and tools are not affected
        self.assertCountEqual(self.area_1.adjustment_request_reviewers.all(), [self.other_reviewer])
        self.assertCountEqual(self.user.adjustment_request_reviewer_on_tools.all(), [self.tool_1])

    def test_add_and_remove_access_request_areas(self):
        self.submit_user_form(**{self.access_areas_field: [self.area_1, self.area_2]})
        self.assertCountEqual(self.user.access_request_reviewer_on_areas.all(), [self.area_1, self.area_2])
        self.submit_user_form(**{self.access_areas_field: []})
        self.assertFalse(self.user.access_request_reviewer_on_areas.exists())
        # Other reviewers and adjustment request areas are not affected
        self.assertCountEqual(self.area_1.access_request_reviewers.all(), [self.other_reviewer])
        self.assertCountEqual(self.user.adjustment_request_reviewer_on_areas.all(), [self.area_1])

    def test_migration_keeps_existing_behavior(self):
        migration = import_module("NEMO.migrations.0164_facility_managers_can_review_requests")
        migration.keep_existing_reviewers_only(apps, connection.schema_editor())
        for item, included in ((self.tool_1, False), (self.tool_2, True), (self.area_1, False), (self.area_2, True)):
            item.refresh_from_db()
            self.assertEqual(item.facility_managers_can_review_adjustment_requests, included)
        self.assertFalse(self.area_1.facility_managers_can_review_access_requests)
        self.assertTrue(self.area_2.facility_managers_can_review_access_requests)
