from types import SimpleNamespace
from unittest.mock import patch

from django.http import HttpResponse
from django.test import TestCase, override_settings
from django.urls import NoReverseMatch, Resolver404, get_script_prefix, include, path, set_script_prefix

from NEMO.models import LandingPageChoice
from NEMO.tests.test_utilities import NEMOTestCaseMixin
from NEMO.views.landing import valid_url_for_landing


def namespace_test_view(request):
    return HttpResponse()


urlpatterns = [
    path(
        "namespace/",
        include(
            ([path("destination/", namespace_test_view, name="destination")], "landing_tests"),
            namespace="landing_tests",
        ),
    ),
]


class LandingPageChoiceUrlTests(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        self.login_as_user()
        self.slash_prefixed_choice = self.create_choice("Slash-prefixed", "/calendar")
        self.relative_choice = self.create_choice("View name", "calendar")
        self.unknown_view_choice = self.create_choice("Unknown view name", "missing-view-name")
        self.query_choice = self.create_choice("Query", "/calendar?view=week&year=2026#today")
        self.resolved_choice = self.create_choice("Resolved", "/tool_control/123/?view=history#top")
        self.unresolved_choice = self.create_choice("Unresolved", "/custom-page?tab=details#section")
        self.create_choice("External", "https://example.com/calendar")
        self.create_choice("Protocol-relative", "//example.com/calendar")
        self.create_choice("File", "file:///tmp/document")

    @staticmethod
    def create_choice(name, url):
        return LandingPageChoice.objects.create(image="choice.png", name=name, url=url, display_order=1)

    def assert_choice_href(self, response, expected_url):
        self.assertContains(response, f'href="{expected_url}"')

    def get_landing_response(self, script_name=""):
        current_script_prefix = get_script_prefix()
        set_script_prefix(f"{script_name.rstrip('/')}/" if script_name else "/")
        try:
            return self.client.get("/", SCRIPT_NAME=script_name)
        finally:
            set_script_prefix(current_script_prefix)

    def test_request_script_name_is_included_on_first_and_repeated_requests(self):
        for _ in range(2):
            response = self.get_landing_response("/shared")
            self.assertEqual(response.status_code, 200)
            self.assert_choice_href(response, "/shared/calendar")
            self.assert_choice_href(response, "/shared/calendar/")
            self.assertNotContains(response, 'href="missing-view-name"')

    def test_named_route_is_reversed_with_script_prefix(self):
        choice = self.create_choice("Named route", "calendar")
        current_script_prefix = get_script_prefix()
        set_script_prefix("/shared/")
        try:
            self.assertEqual(choice.external_url(), "/shared/calendar/")
        finally:
            set_script_prefix(current_script_prefix)

    def test_external_scheme_is_preserved(self):
        choice = self.create_choice("File URL", "file:///tmp/document")

        self.assertEqual(choice.external_url(), "file:///tmp/document")

    @override_settings(ROOT_URLCONF="NEMO.tests.test_landing")
    def test_namespaced_route_name_is_reversed(self):
        choice = self.create_choice("Namespaced route", "landing_tests:destination")
        current_script_prefix = get_script_prefix()
        set_script_prefix("/shared/")
        try:
            self.assertEqual(choice.external_url(), "/shared/namespace/destination/")
        finally:
            set_script_prefix(current_script_prefix)

    def test_local_choice_urls_are_joined_once_under_request_script_name(self):
        response = self.get_landing_response("/shared")

        self.assertEqual(response.status_code, 200)
        self.assert_choice_href(response, "/shared/calendar")
        self.assert_choice_href(response, "/shared/calendar/")
        self.assert_choice_href(response, "/shared/calendar?view=week&amp;year=2026#today")
        self.assert_choice_href(response, "/shared/tool_control/123/?view=history#top")
        self.assert_choice_href(response, "/shared/custom-page?tab=details#section")
        self.assertEqual(self.slash_prefixed_choice.url, "/calendar")
        self.assertEqual(self.relative_choice.url, "calendar")
        self.assertEqual(self.query_choice.url, "/calendar?view=week&year=2026#today")
        self.assertEqual(self.resolved_choice.url, "/tool_control/123/?view=history#top")

    def test_resolved_url_falls_back_when_route_cannot_be_reversed(self):
        with patch("NEMO.models.reverse", side_effect=NoReverseMatch):
            response = self.get_landing_response("/shared")

        self.assertEqual(response.status_code, 200)
        self.assert_choice_href(response, "/shared/tool_control/123/?view=history#top")

    def test_validation_resolves_stored_local_url_without_query_or_fragment(self):
        with patch("NEMO.views.landing.resolve") as resolve_url:
            self.assertTrue(valid_url_for_landing("/calendar%20name/?view=week#today"))
            resolve_url.assert_called_once_with("/calendar name/")

        with patch("NEMO.views.landing.resolve") as resolve_url:
            self.assertTrue(valid_url_for_landing("/sharedness/calendar/"))
            resolve_url.assert_called_once_with("/sharedness/calendar/")

    def test_validation_rejects_unknown_bare_view_name(self):
        with patch("NEMO.views.landing.reverse", side_effect=NoReverseMatch):
            self.assertFalse(valid_url_for_landing("missing-view-name"))

    def test_validation_rejects_unresolved_local_url(self):
        with patch("NEMO.views.landing.resolve", side_effect=Resolver404):
            self.assertFalse(valid_url_for_landing("/missing-page?tab=details#section"))

    def test_validation_accepts_internal_url_that_resolves_after_appending_slash(self):
        self.assertTrue(valid_url_for_landing("/calendar"))

    @override_settings(APPEND_SLASH=False)
    def test_validation_rejects_internal_url_without_slash_when_append_slash_is_disabled(self):
        self.assertFalse(valid_url_for_landing("/calendar"))

    def test_validation_checks_external_and_protocol_relative_urls(self):
        with patch("NEMO.views.landing.requests.head", return_value=SimpleNamespace(status_code=200)) as head:
            self.assertTrue(valid_url_for_landing("https://example.com/calendar"))
            self.assertTrue(valid_url_for_landing("//example.com/calendar"))

        head.assert_any_call("https://example.com/calendar", timeout=0.3)
        head.assert_any_call("//example.com/calendar", timeout=0.3)
        with patch("NEMO.views.landing.requests.head", return_value=SimpleNamespace(status_code=404)):
            self.assertFalse(valid_url_for_landing("https://example.com/calendar"))
            self.assertFalse(valid_url_for_landing("//example.com/calendar"))
        with patch("NEMO.views.landing.requests.head", side_effect=TimeoutError):
            self.assertFalse(valid_url_for_landing("https://example.com/calendar"))

    def test_root_deployment_does_not_add_a_double_slash(self):
        response = self.get_landing_response()

        self.assertEqual(response.status_code, 200)
        self.assert_choice_href(response, "/calendar")
        self.assert_choice_href(response, "/calendar/")
        self.assertNotContains(response, 'href="missing-view-name"')
        self.assertNotContains(response, 'href="//calendar"')

    @override_settings(FORCE_SCRIPT_NAME="/forced")
    def test_force_script_name_is_included(self):
        response = self.get_landing_response("/forced")

        self.assertEqual(response.status_code, 200)
        self.assert_choice_href(response, "/forced/calendar")

    def test_external_and_protocol_relative_urls_are_not_prefixed(self):
        response = self.get_landing_response("/shared")

        self.assertEqual(response.status_code, 200)
        self.assert_choice_href(response, "https://example.com/calendar")
        self.assert_choice_href(response, "//example.com/calendar")
        self.assert_choice_href(response, "file:///tmp/document")

    @override_settings(ALLOW_CONDITIONAL_URLS=False)
    def test_named_route_passes_optional_url_validation(self):
        self.create_choice("Named calendar", "calendar")
        with patch("NEMO.views.landing.requests.head", return_value=SimpleNamespace(status_code=200)) as head:
            response = self.get_landing_response("/shared")

        self.assertEqual(response.status_code, 200)
        self.assert_choice_href(response, "/shared/calendar/")
        self.assert_choice_href(response, "https://example.com/calendar")
        self.assertNotContains(response, 'href="missing-view-name"')
        self.assertNotContains(response, 'href="/shared/custom-page?tab=details#section"')
        self.assertNotIn(("calendar",), [call.args for call in head.call_args_list])
