from datetime import date
from time import sleep
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from django.core.cache import cache
from django.test import TestCase, override_settings

from NEMO.models import Account, Project, User
from NEMO.billing_service import billing_service


class ProjectLeadsCacheTests(TestCase):
    project_lead_url = "https://billing.example.org/project_leads"
    cost_activity_url = "https://billing.example.org/cost_activity"
    billing_service = {
        "available": True,
        "project_lead_url": project_lead_url,
        "cost_activity_url": cost_activity_url,
        "keyword_arguments": {},
    }

    def setUp(self):
        cache.clear()
        self.user = User.objects.create(username="manager", first_name="Project", last_name="Manager")
        account = Account.objects.create(name="Managed account")
        self.project = Project.objects.create(name="Managed project", application_identifier="MANAGED", account=account)
        self.project_lead = {
            "username": self.user.username,
            "first_name": self.user.first_name,
            "last_name": self.user.last_name,
            "application_name": self.project.application_identifier,
        }

    @staticmethod
    def response(data, status_code=200):
        return SimpleNamespace(status_code=status_code, json=lambda: data)

    def test_project_leads_are_cached_for_one_hour(self):
        response = self.response({"d": [self.project_lead]})
        with patch("NEMO.billing_service.get", return_value=response) as billing_get:
            with patch("NEMO.billing_service.cache.set", wraps=cache.set) as cache_set:
                self.assertEqual(billing_service._get_project_leads(self.project_lead_url, {}), [self.project_lead])
                self.assertEqual(billing_service._get_project_leads(self.project_lead_url, {}), [self.project_lead])

        billing_get.assert_called_once_with(self.project_lead_url, params={"$format": "json"})
        cache_set.assert_called_once()
        self.assertEqual(cache_set.call_args.kwargs["timeout"], 60 * 60)

    def test_empty_project_lead_lists_are_cached(self):
        with patch("NEMO.billing_service.get", return_value=self.response({"d": []})) as billing_get:
            self.assertEqual(billing_service._get_project_leads(self.project_lead_url, {}), [])
            self.assertEqual(billing_service._get_project_leads(self.project_lead_url, {}), [])

        billing_get.assert_called_once()

    @override_settings(BILLING_SERVICE={**billing_service, "project_leads_cache_timeout": 45})
    def test_custom_cache_timeout_is_used(self):
        response = self.response({"d": []})
        with patch("NEMO.billing_service.get", return_value=response) as billing_get:
            with patch("NEMO.billing_service.cache.set", wraps=cache.set) as cache_set:
                self.assertEqual(billing_service._get_project_leads(self.project_lead_url, {}), [])

        billing_get.assert_called_once()
        self.assertEqual(cache_set.call_args.kwargs["timeout"], 45)

    @override_settings(BILLING_SERVICE={**billing_service, "project_leads_cache_timeout": 1})
    def test_cached_project_leads_expire_after_configured_timeout(self):
        response = self.response({"d": []})
        with patch("NEMO.billing_service.get", return_value=response) as billing_get:
            self.assertEqual(billing_service._get_project_leads(self.project_lead_url, {}), [])
            sleep(1.1)
            self.assertEqual(billing_service._get_project_leads(self.project_lead_url, {}), [])

        self.assertEqual(billing_get.call_count, 2)

    @override_settings(BILLING_SERVICE={**billing_service, "project_leads_cache_timeout": 0})
    def test_zero_timeout_disables_cache_reads_and_writes(self):
        self.assertIsNone(billing_service._project_leads_cache_key(self.project_lead_url, {}))
        with patch("NEMO.billing_service.cache.get") as cache_get:
            with patch("NEMO.billing_service.cache.set") as cache_set:
                with patch("NEMO.billing_service.get", return_value=self.response({"d": []})) as billing_get:
                    self.assertEqual(billing_service._get_project_leads(self.project_lead_url, {}), [])
                    self.assertEqual(billing_service._get_project_leads(self.project_lead_url, {}), [])

        self.assertEqual(billing_get.call_count, 2)
        cache_get.assert_not_called()
        cache_set.assert_not_called()

    @override_settings(BILLING_SERVICE=billing_service)
    def test_managed_projects_and_billing_dict_share_cached_project_leads(self):
        def billing_response(url, **kwargs):
            if url == self.cost_activity_url:
                return self.response({"d": []})
            return self.response({"d": [self.project_lead]})

        with patch("NEMO.billing_service.get", side_effect=billing_response) as billing_get:
            managed_projects = billing_service.get_managed_projects(self.user)
            spending = billing_service.billing_dict(date(2024, 1, 1), date(2024, 2, 1), self.user, "")

        self.assertIn(self.project, managed_projects)
        self.assertIn("spending", spending)
        self.assertEqual(
            [call_args for call_args in billing_get.call_args_list if call_args.args[0] == self.project_lead_url],
            [call(self.project_lead_url, params={"$format": "json"})],
        )

    def test_timeout_changes_across_consumers_use_distinct_cache_entries(self):
        def billing_response(url, **kwargs):
            return self.response({"d": []})

        with patch("NEMO.billing_service.get", side_effect=billing_response) as billing_get:
            with override_settings(BILLING_SERVICE={**self.billing_service, "project_leads_cache_timeout": 30}):
                managed_projects = billing_service.get_managed_projects(self.user)
            with override_settings(BILLING_SERVICE={**self.billing_service, "project_leads_cache_timeout": 60}):
                spending = billing_service.billing_dict(date(2024, 1, 1), date(2024, 2, 1), self.user, "")

        self.assertNotIn(self.project, managed_projects)
        self.assertIn("spending", spending)
        project_lead_requests = [
            call_args for call_args in billing_get.call_args_list if call_args.args[0] == self.project_lead_url
        ]
        self.assertEqual(len(project_lead_requests), 2)

    def test_endpoint_and_request_configuration_isolated_in_cache_key(self):
        first_url = "https://billing.example.org/first"
        second_url = "https://billing.example.org/second"
        first_headers = {"Authorization": "Bearer first-secret"}
        second_headers = {"Authorization": "Bearer second-secret"}
        with patch("NEMO.billing_service.get", return_value=self.response({"d": []})) as billing_get:
            billing_service._get_project_leads(first_url, {"headers": first_headers})
            billing_service._get_project_leads(first_url, {"headers": second_headers})
            billing_service._get_project_leads(second_url, {"headers": first_headers})

        self.assertEqual(billing_get.call_count, 3)
        for key in (
            billing_service._project_leads_cache_key(first_url, {"headers": first_headers}),
            billing_service._project_leads_cache_key(first_url, {"headers": second_headers}),
        ):
            self.assertNotIn("first-secret", key)
            self.assertNotIn("second-secret", key)

    def test_unfingerprintable_request_configuration_bypasses_cache(self):
        keyword_arguments = {"auth": object()}
        self.assertIsNone(billing_service._project_leads_cache_key(self.project_lead_url, keyword_arguments))
        with patch("NEMO.billing_service.get", return_value=self.response({"d": []})) as billing_get:
            billing_service._get_project_leads(self.project_lead_url, keyword_arguments)
            billing_service._get_project_leads(self.project_lead_url, keyword_arguments)

        self.assertEqual(billing_get.call_count, 2)

    def test_http_json_and_shape_failures_are_not_cached(self):
        responses = [
            self.response({"d": []}, status_code=503),
            SimpleNamespace(status_code=200, json=Mock(side_effect=ValueError("invalid json"))),
            self.response({"d": [{"application_name": "MISSING FIELDS"}]}),
        ]
        for bad_response in responses:
            with self.subTest(response=bad_response):
                cache.clear()
                with patch("NEMO.billing_service.get", side_effect=[bad_response, bad_response]) as billing_get:
                    with self.assertRaises((ValueError, KeyError)):
                        billing_service._get_project_leads(self.project_lead_url, {})
                    with self.assertRaises((ValueError, KeyError)):
                        billing_service._get_project_leads(self.project_lead_url, {})

                self.assertEqual(billing_get.call_count, 2)

    def test_cache_backend_failures_fall_back_to_billing_request(self):
        with patch("NEMO.billing_service.cache.get", side_effect=RuntimeError("cache unavailable")):
            with patch("NEMO.billing_service.cache.set", side_effect=RuntimeError("cache unavailable")):
                with patch("NEMO.billing_service.get", return_value=self.response({"d": []})) as billing_get:
                    self.assertEqual(billing_service._get_project_leads(self.project_lead_url, {}), [])
                    self.assertEqual(billing_service._get_project_leads(self.project_lead_url, {}), [])

        self.assertEqual(billing_get.call_count, 2)

    @override_settings(BILLING_SERVICE=billing_service)
    def test_force_pi_does_not_fetch_project_leads(self):
        with patch("NEMO.billing_service.get", return_value=self.response({"d": []})) as billing_get:
            billing_service.billing_dict(date(2024, 1, 1), date(2024, 2, 1), self.user, "", force_pi=True)

        billing_get.assert_called_once()
        self.assertEqual(billing_get.call_args.args[0], self.cost_activity_url)
