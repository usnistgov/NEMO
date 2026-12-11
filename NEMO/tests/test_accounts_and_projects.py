from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from NEMO.models import Account, Project, User
from NEMO.tests.test_utilities import NEMOTestCaseMixin


class ManagedProjectsViewTests(NEMOTestCaseMixin, TestCase):
    billing_service = {
        "available": True,
        "project_lead_url": "https://billing.example.org/project_leads",
        "keyword_arguments": {},
    }

    def setUp(self):
        cache.clear()
        self.manager = User.objects.create(username="manager", first_name="Project", last_name="Manager")
        self.direct_active = self.create_project("NEMO Active", "SHARED")
        self.billing_active = self.create_project("Billing Active", "BILLING-ACTIVE")
        self.direct_inactive = self.create_project("NEMO Inactive", "SHARED-INACTIVE", active=False)
        self.billing_inactive = self.create_project("Billing Inactive", "BILLING-INACTIVE", active=False)
        self.unrelated = self.create_project("Unrelated", "UNRELATED")
        self.manager.managed_projects.add(self.direct_active, self.direct_inactive)
        self.client.force_login(self.manager)

    @staticmethod
    def create_project(name, application_identifier, active=True):
        account = Account.objects.create(name=f"{name} account")
        return Project.objects.create(
            name=name,
            application_identifier=application_identifier,
            account=account,
            active=active,
        )

    def billing_response(self, project_leads):
        return SimpleNamespace(json=lambda: {"d": project_leads})

    @override_settings(BILLING_SERVICE=billing_service)
    def test_displays_nemo_and_billing_projects_once_in_active_first_order(self):
        project_leads = [
            {
                "username": self.manager.username,
                "first_name": self.manager.first_name,
                "last_name": self.manager.last_name,
                "application_name": "SHARED",
            },
            {
                "username": self.manager.username,
                "first_name": self.manager.first_name,
                "last_name": self.manager.last_name,
                "application_name": "SHARED",
            },
            {
                "username": self.manager.username,
                "first_name": self.manager.first_name,
                "last_name": self.manager.last_name,
                "application_name": "BILLING-ACTIVE",
            },
            {
                "username": self.manager.username,
                "first_name": self.manager.first_name,
                "last_name": self.manager.last_name,
                "application_name": "BILLING-INACTIVE",
            },
            {
                "username": "another-user",
                "first_name": "Another",
                "last_name": "User",
                "application_name": "UNRELATED",
            },
        ]
        with patch("NEMO.billing_service.get", return_value=self.billing_response(project_leads)) as billing_get:
            response = self.client.get(reverse("projects"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            list(response.context["managed_projects"]),
            [self.billing_active, self.direct_active, self.billing_inactive, self.direct_inactive],
        )
        self.assertNotIn(self.unrelated, response.context["managed_projects"])
        self.assertContains(response, "Inactive projects")
        billing_get.assert_called_once()

    @override_settings(BILLING_SERVICE={"available": False})
    def test_displays_nemo_projects_when_billing_service_is_unavailable(self):
        with patch("NEMO.billing_service.get") as billing_get:
            response = self.client.get(reverse("projects"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["managed_projects"]), [self.direct_active, self.direct_inactive])
        billing_get.assert_not_called()

    @override_settings(BILLING_SERVICE=billing_service)
    def test_displays_nemo_projects_when_billing_service_fails(self):
        with patch("NEMO.billing_service.get", side_effect=RuntimeError("billing unavailable")):
            response = self.client.get(reverse("projects"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["managed_projects"]), [self.direct_active, self.direct_inactive])
