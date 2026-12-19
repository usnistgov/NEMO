from datetime import date, datetime

from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse

from NEMO.exceptions import InvalidCustomizationException
from NEMO.models import EmailNotificationType, User, UserPreferences
from NEMO.tests.test_utilities import NEMOTestCaseMixin
from NEMO.utilities import date_input_format, datetime_input_format
from NEMO.views.customization import (
    ApplicationCustomization,
    CustomizationBase,
    RecurringChargesCustomization,
    UserCustomization,
)


class CustomizationGetMethodsTestCase(NEMOTestCaseMixin, TestCase):
    """Tests for CustomizationBase get, get_bool, get_list, get_list_int, get_int, get_date, get_datetime."""

    def test_get_returns_default_when_not_set(self):
        value = ApplicationCustomization.get("facility_name")
        self.assertEqual(value, "Facility")

    def test_get_returns_set_value_wrong_class(self):
        # facility_name is a ToolCustomization, but it should work anyway (and display a warning)
        ApplicationCustomization.set("facility_name", "My Lab")
        value = ApplicationCustomization.get("facility_name")
        self.assertEqual(value, "My Lab")

    def test_get_returns_set_value(self):
        ApplicationCustomization.set("facility_name", "My Lab")
        value = ApplicationCustomization.get("facility_name")
        self.assertEqual(value, "My Lab")

    def test_get_raises_for_unknown_name(self):
        with self.assertRaises(InvalidCustomizationException):
            ApplicationCustomization.get("nonexistent_key")

    def test_get_no_raise_returns_default_for_unknown_name(self):
        # raise_exception=False but unknown key still raises because it's checked before DB access
        with self.assertRaises(InvalidCustomizationException):
            ApplicationCustomization.get("nonexistent_key", raise_exception=False)

    def test_get_bool_false_when_not_set(self):
        # "self_log_in" defaults to "" which is not "enabled"
        result = ApplicationCustomization.get_bool("self_log_in")
        self.assertFalse(result)

    def test_get_bool_true_when_enabled(self):
        ApplicationCustomization.set("self_log_in", "enabled")
        result = ApplicationCustomization.get_bool("self_log_in")
        self.assertTrue(result)

    def test_get_bool_false_when_set_to_other_value(self):
        ApplicationCustomization.set("self_log_in", "disabled")
        result = ApplicationCustomization.get_bool("self_log_in")
        self.assertFalse(result)

    def test_get_int_returns_none_for_empty_default(self):
        # "default_badge_reader_id" defaults to ""
        result = ApplicationCustomization.get_int("default_badge_reader_id")
        self.assertIsNone(result)

    def test_get_int_returns_integer(self):
        ApplicationCustomization.set("default_badge_reader_id", "42")
        result = ApplicationCustomization.get_int("default_badge_reader_id")
        self.assertEqual(result, 42)

    def test_get_int_returns_default_for_non_integer(self):
        ApplicationCustomization.set("default_badge_reader_id", "not_a_number")
        result = ApplicationCustomization.get_int("default_badge_reader_id", default=99)
        self.assertEqual(result, 99)

    def test_get_list_returns_empty_for_empty_value(self):
        ApplicationCustomization.set("self_log_in", "")
        result = ApplicationCustomization.get_list("self_log_in")
        self.assertEqual(result, [])

    def test_get_list_returns_single_item(self):
        ApplicationCustomization.set("self_log_in", "item1")
        result = ApplicationCustomization.get_list("self_log_in")
        self.assertEqual(result, ["item1"])

    def test_get_list_returns_multiple_items(self):
        ApplicationCustomization.set("self_log_in", "item1,item2,item3")
        result = ApplicationCustomization.get_list("self_log_in")
        self.assertEqual(result, ["item1", "item2", "item3"])

    def test_get_list_strips_whitespace(self):
        ApplicationCustomization.set("self_log_in", " item1 , item2 , item3 ")
        result = ApplicationCustomization.get_list("self_log_in")
        self.assertEqual(result, ["item1", "item2", "item3"])

    def test_get_list_int_returns_empty_for_empty_value(self):
        ApplicationCustomization.set("default_badge_reader_id", "")
        result = ApplicationCustomization.get_list_int("default_badge_reader_id")
        self.assertEqual(result, [])

    def test_get_list_int_returns_integers(self):
        ApplicationCustomization.set("default_badge_reader_id", "1,2,3")
        result = ApplicationCustomization.get_list_int("default_badge_reader_id")
        self.assertEqual(result, [1, 2, 3])

    def test_get_list_int_skips_non_integers(self):
        ApplicationCustomization.set("default_badge_reader_id", "1,abc,3")
        result = ApplicationCustomization.get_list_int("default_badge_reader_id")
        self.assertEqual(result, [1, 3])

    def test_get_date_returns_none_for_empty_value(self):
        ApplicationCustomization.set("self_log_in", "")
        result = ApplicationCustomization.get_date("self_log_in")
        self.assertIsNone(result)

    def test_get_date_returns_date_object(self):
        test_date = date(2024, 6, 15)
        ApplicationCustomization.set("self_log_in", test_date.strftime(date_input_format))
        result = ApplicationCustomization.get_date("self_log_in")
        self.assertEqual(result, test_date)

    def test_get_datetime_returns_none_for_empty_value(self):
        ApplicationCustomization.set("self_log_in", "")
        result = ApplicationCustomization.get_datetime("self_log_in")
        self.assertIsNone(result)

    def test_get_datetime_returns_datetime_object(self):
        test_datetime = datetime(2024, 6, 15, 10, 30, 0)
        ApplicationCustomization.set("self_log_in", test_datetime.strftime(datetime_input_format))
        result = ApplicationCustomization.get_datetime("self_log_in")
        self.assertEqual(result, test_datetime)

    def test_set_clears_value_when_empty(self):
        ApplicationCustomization.set("facility_name", "My Lab")
        ApplicationCustomization.set("facility_name", "")
        value = ApplicationCustomization.get("facility_name")
        self.assertEqual(value, "Facility")  # back to default

    def test_set_raises_for_unknown_name(self):
        with self.assertRaises(InvalidCustomizationException):
            ApplicationCustomization.set("nonexistent_key", "value")

    def test_get_uses_cache(self):
        ApplicationCustomization.set("facility_name", "Cached Lab")
        # Second call should hit cache
        value = ApplicationCustomization.get("facility_name")
        self.assertEqual(value, "Cached Lab")

    def test_get_without_cache(self):
        ApplicationCustomization.set("facility_name", "Direct Lab")
        value = ApplicationCustomization.get("facility_name", use_cache=False)
        self.assertEqual(value, "Direct Lab")

    def test_invalidate_cache_forces_reload(self):
        ApplicationCustomization.set("facility_name", "Before Invalidate")
        CustomizationBase.invalidate_cache()
        value = ApplicationCustomization.get("facility_name")
        self.assertEqual(value, "Before Invalidate")


class UserPreferenceDefaultsTestCase(NEMOTestCaseMixin, TestCase):
    notification_defaults = {
        "user_preference_default_usage_reminder_emails": "email_send_usage_reminders",
        "user_preference_default_reservation_reminder_emails": "email_send_reservation_reminders",
        "user_preference_default_reservation_ending_reminder_emails": "email_send_reservation_ending_reminders",
    }
    recurring_charges_default = "recurring_charges_default_send_reminder_emails"
    recurring_charges_preference = "email_send_recurring_charges_reminder_emails"

    def setUp(self):
        self.admin = User.objects.create(
            username="customization_admin",
            first_name="Customization",
            last_name="Admin",
            email="admin@example.com",
            is_superuser=True,
        )
        self.login_as(self.admin)

    def test_user_customization_save_does_not_change_recurring_charges_default(self):
        post_data = {
            "user_preference_default_usage_reminder_emails": "off",
            "user_preference_default_reservation_reminder_emails": "enabled",
            "user_preference_default_reservation_ending_reminder_emails": "off",
        }
        for recurring_default in ("enabled", "off"):
            with self.subTest(recurring_default=recurring_default):
                RecurringChargesCustomization.set(self.recurring_charges_default, recurring_default)

                response = self.client.post(reverse("customize", args=["user"]), data=post_data)

                self.assertEqual(response.status_code, 302)
                self.assertEqual(RecurringChargesCustomization.get(self.recurring_charges_default), recurring_default)

    def test_users_snapshot_defaults_when_preferences_are_first_created(self):
        for customization_name, value in {
            "user_preference_default_usage_reminder_emails": "off",
            "user_preference_default_reservation_reminder_emails": "off",
            "user_preference_default_reservation_ending_reminder_emails": "enabled",
        }.items():
            UserCustomization.set(customization_name, value)
        RecurringChargesCustomization.set(self.recurring_charges_default, "off")

        first_user = User.objects.create(
            username="new_user_one", first_name="New", last_name="One", email="one@example.com"
        )
        self.assertIsNone(first_user.preferences_id)
        first_preferences = first_user.get_preferences()

        self.assertEqual(first_preferences.email_send_usage_reminders, EmailNotificationType.OFF)
        self.assertEqual(first_preferences.email_send_reservation_reminders, EmailNotificationType.OFF)
        self.assertEqual(first_preferences.email_send_reservation_ending_reminders, EmailNotificationType.BOTH_EMAILS)
        self.assertEqual(first_preferences.email_send_recurring_charges_reminder_emails, EmailNotificationType.OFF)

        for customization_name in self.notification_defaults:
            UserCustomization.set(customization_name, "enabled")
        RecurringChargesCustomization.set(self.recurring_charges_default, "enabled")
        second_user = User.objects.create(
            username="new_user_two", first_name="New", last_name="Two", email="two@example.com"
        )
        second_preferences = second_user.get_preferences()

        for preferences_field in self.notification_defaults.values():
            self.assertEqual(getattr(second_preferences, preferences_field), EmailNotificationType.BOTH_EMAILS)
        self.assertEqual(
            getattr(second_preferences, self.recurring_charges_preference), EmailNotificationType.BOTH_EMAILS
        )
        self.assertEqual(first_preferences.email_send_usage_reminders, EmailNotificationType.OFF)
        self.assertEqual(first_preferences.email_send_reservation_reminders, EmailNotificationType.OFF)
        self.assertEqual(first_preferences.email_send_reservation_ending_reminders, EmailNotificationType.BOTH_EMAILS)
        self.assertEqual(first_preferences.email_send_recurring_charges_reminder_emails, EmailNotificationType.OFF)

    def test_admin_created_user_has_notifications_on_when_defaults_are_unset(self):
        for customization_name in self.notification_defaults:
            UserCustomization.set(customization_name, "")
        RecurringChargesCustomization.set(self.recurring_charges_default, "")

        response = self.client.post(
            reverse("create_or_modify_user", args=["new"]),
            {
                "username": "admin_created_user",
                "first_name": "Admin",
                "last_name": "Created",
                "email": "created@example.com",
                "is_active": "on",
                "training_required": "on",
            },
        )

        self.assertEqual(response.status_code, 302)
        created_user = User.objects.get(username="admin_created_user")
        self.assertEqual(self.client.post(reverse("impersonate"), data={"user_id": created_user.pk}).status_code, 302)
        response = self.client.get(reverse("user_preferences"))

        self.assertEqual(response.status_code, 200)
        created_user.refresh_from_db()
        for preferences_field in self.notification_defaults.values():
            self.assertEqual(getattr(created_user.preferences, preferences_field), EmailNotificationType.BOTH_EMAILS)
            self.assertRegex(
                response.content.decode(),
                rf'<input[^>]*name="{preferences_field}"[^>]*value="{EmailNotificationType.BOTH_EMAILS}"[^>]*checked',
            )

    def test_new_user_creation_preserves_explicit_preferences(self):
        preferences = UserPreferences.objects.create(email_send_usage_reminders=EmailNotificationType.MAIN_EMAIL)

        user = User.objects.create(
            username="explicit_preferences_user",
            first_name="Explicit",
            last_name="Preferences",
            email="preferences@example.com",
            preferences=preferences,
        )

        self.assertEqual(user.preferences_id, preferences.pk)
        self.assertEqual(user.get_preferences().email_send_usage_reminders, EmailNotificationType.MAIN_EMAIL)

    def test_existing_users_keep_preferences_and_legacy_lazy_defaults(self):
        existing_user = User.objects.create(
            username="existing_user", first_name="Existing", last_name="User", email="existing@example.com"
        )
        existing_preferences = existing_user.get_preferences()
        existing_preferences.email_send_usage_reminders = EmailNotificationType.MAIN_EMAIL
        existing_preferences.save()

        legacy_user = User.objects.create(
            username="legacy_user", first_name="Legacy", last_name="User", email="legacy@example.com"
        )

        for customization_name in self.notification_defaults:
            UserCustomization.set(customization_name, "off")
        RecurringChargesCustomization.set(self.recurring_charges_default, "off")

        existing_preferences.refresh_from_db()
        self.assertEqual(existing_preferences.email_send_usage_reminders, EmailNotificationType.MAIN_EMAIL)

        self.assertIsNone(legacy_user.preferences_id)
        legacy_preferences = legacy_user.get_preferences()
        self.assertEqual(legacy_preferences.email_send_usage_reminders, EmailNotificationType.OFF)
        self.assertEqual(legacy_preferences.email_send_reservation_reminders, EmailNotificationType.OFF)
        self.assertEqual(legacy_preferences.email_send_reservation_ending_reminders, EmailNotificationType.OFF)
        self.assertEqual(legacy_preferences.email_send_recurring_charges_reminder_emails, EmailNotificationType.OFF)


class ExtraFooterCustomizationTestCase(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        self.admin = User.objects.create(
            username="footer_admin",
            first_name="Footer",
            last_name="Admin",
            email="footer_admin@example.com",
            is_superuser=True,
        )
        self.login_as(self.admin)

    def test_application_customization_displays_extra_footer_and_no_links_help(self):
        self.assertEqual(ApplicationCustomization.get("extra_footer"), "")
        response = self.client.get(reverse("customization", args=["application"]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="extra_footer"')
        self.assertContains(response, "no_links")

    def test_save_valid_and_invalid_extra_footer(self):
        custom_html = '<br>{% if not no_links %}<a href="https://example.org">Operated by My Lab</a>{% else %}Operated by My Lab{% endif %}'
        response = self.client.post(
            reverse("customize", args=["application"]),
            data={
                "facility_name": "Facility",
                "site_title": "NEMO",
                "extra_footer": custom_html,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ApplicationCustomization.get("extra_footer"), custom_html)

        invalid_response = self.client.post(
            reverse("customize", args=["application"]),
            data={
                "facility_name": "Facility",
                "site_title": "NEMO",
                "extra_footer": "{% if not no_links %}unclosed",
            },
        )
        self.assertEqual(invalid_response.status_code, 200)
        self.assertContains(invalid_response, "has-error")
        self.assertEqual(ApplicationCustomization.get("extra_footer"), custom_html)

    def test_footer_renders_extra_footer_with_and_without_no_links(self):
        custom_html = '- {% if not no_links %}<a href="https://example.org">My Lab</a>{% else %}My Lab{% endif %}'
        ApplicationCustomization.set("extra_footer", custom_html)

        landing_response = self.client.get(reverse("landing"))
        self.assertEqual(landing_response.status_code, 200)
        self.assertContains(landing_response, "Developed by CNST, NIST")
        self.assertContains(landing_response, '<a href="https://example.org">My Lab</a>')

        no_links_footer = render_to_string(
            "base/footer.html",
            {"customizations": CustomizationBase.get_all(), "no_links": True},
        )
        self.assertIn("My Lab", no_links_footer)
        self.assertNotIn("https://example.org", no_links_footer)
        self.assertNotIn("https://www.nist.gov/cnst", no_links_footer)
