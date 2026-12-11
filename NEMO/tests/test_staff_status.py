import csv
from datetime import datetime, time, timedelta
from io import StringIO

from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from NEMO.models import Closure, ClosureTime, StaffAbsence, StaffAbsenceType, StaffAvailability
from NEMO.tests.test_utilities import NEMOTestCaseMixin
from NEMO.views.customization import StatusDashboardCustomization
from NEMO.views.status_dashboard import closures_dict, export_staff_status, staff_absences_dict


class StaffStatusWeeksTests(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        self.user = self.login_as_user()
        self.user.is_staff = True
        self.user.save()
        self.staff_availability = StaffAvailability.objects.create(staff_member=self.user)
        self.preferences = self.user.get_preferences()
        self.preferences.staff_status_view = "week"
        self.preferences.save()
        self.status_url = reverse("status_dashboard")
        self.csv_url = reverse("status_dashboard_tab", args=["staff"])

    def request_week(self, timestamp=None):
        timestamp = timestamp or int(datetime.now().timestamp())
        return self.client.get(self.status_url, {"interest": "staff", "timestamp": timestamp, "view": "week"})

    def request_csv_week(self, timestamp=None):
        timestamp = timestamp or int(datetime.now().timestamp())
        response = self.client.get(self.csv_url, {"timestamp": timestamp, "view": "week", "csv": "true"})
        return response

    @staticmethod
    def preference_form_data(form):
        data = {}
        for field_name in form.fields:
            value = form[field_name].value()
            data[field_name] = "" if value is None else value
        return data

    @staticmethod
    def repeated_dates_by_day(days):
        dates_by_day = {}
        for day in days:
            dates_by_day.setdefault(day.day, []).append(day.date())
        return [dates for dates in dates_by_day.values() if len(dates) > 1]

    def test_week_preference_expands_display_but_navigation_moves_one_week(self):
        self.preferences.staff_status_weeks_in_week_view = 4
        self.preferences.save()

        response = self.request_week()

        days = response.context["days"]
        start = days[0].date()
        self.assertEqual(len(days), 28)
        self.assertEqual(response.context["days_length"], 28)
        self.assertEqual(datetime.fromtimestamp(response.context["page_timestamp"]).date(), start + timedelta(days=3))

        next_response = self.request_week(response.context["next"])
        self.assertEqual(next_response.context["days"][0].date(), start + timedelta(weeks=1))
        self.assertEqual(len(next_response.context["days"]), 28)

        previous_response = self.request_week(response.context["prev"])
        self.assertEqual(previous_response.context["days"][0].date(), start - timedelta(weeks=1))

    def test_initial_staff_request_uses_saved_view_and_week_count(self):
        self.preferences.staff_status_weeks_in_week_view = 3
        self.preferences.save()

        response = self.client.get(self.status_url, {"interest": "staff", "timestamp": "", "view": ""})

        days = response.context["days"]
        start = days[0].date()
        self.assertEqual(response.context["page_view"], "week")
        self.assertEqual(len(days), 21)
        self.assertEqual(response.content.count(b'<th class="text-center'), 21)

        next_response = self.client.get(
            self.status_url, {"interest": "staff", "timestamp": response.context["next"], "view": "week"}
        )
        self.assertEqual(next_response.context["days"][0].date(), start + timedelta(weeks=1))
        self.assertEqual(len(next_response.context["days"]), 21)

        previous_response = self.client.get(
            self.status_url,
            {"interest": "staff", "timestamp": response.context["prev"], "view": "week"},
        )
        self.assertEqual(previous_response.context["days"][0].date(), start - timedelta(weeks=1))

    def test_missing_or_empty_view_uses_preference_and_explicit_view_wins(self):
        self.preferences.staff_status_weeks_in_week_view = 3
        self.preferences.save()
        timestamp = int(datetime.now().timestamp())

        for parameters in (
            {"interest": "staff", "timestamp": timestamp},
            {"interest": "staff", "timestamp": timestamp, "view": ""},
        ):
            with self.subTest(parameters=parameters):
                response = self.client.get(self.status_url, parameters)
                self.assertEqual(response.context["page_view"], "week")
                self.assertEqual(len(response.context["days"]), 21)

        self.preferences.staff_status_view = "day"
        self.preferences.save()
        day_response = self.client.get(self.status_url, {"interest": "staff", "timestamp": timestamp, "view": ""})
        self.assertEqual(day_response.context["page_view"], "day")
        self.assertEqual(len(day_response.context["days"]), 1)

        self.preferences.staff_status_view = "month"
        self.preferences.save()
        month_response = self.client.get(self.status_url, {"interest": "staff", "timestamp": timestamp})
        month_days = month_response.context["days"]
        self.assertEqual(month_response.context["page_view"], "month")
        self.assertEqual(month_days[0].day, 1)
        self.assertEqual(month_days[-1].month, month_days[0].month)

        explicit_response = self.client.get(
            self.status_url, {"interest": "staff", "timestamp": timestamp, "view": "week"}
        )
        self.assertEqual(explicit_response.context["page_view"], "week")
        self.assertEqual(len(explicit_response.context["days"]), 21)

    def test_weekday_only_skips_weekends_in_every_displayed_week(self):
        self.preferences.staff_status_weeks_in_week_view = 3
        self.preferences.save()
        StatusDashboardCustomization.set("dashboard_staff_status_weekdays_only", "enabled")

        response = self.request_week()

        days = response.context["days"]
        self.assertEqual(len(days), 15)
        self.assertTrue(all(day.weekday() < 5 for day in days))
        self.assertEqual(days[0].weekday(), 0)
        self.assertEqual(days[-1].weekday(), 4)

    def test_day_and_month_views_ignore_the_week_count(self):
        self.preferences.staff_status_weeks_in_week_view = 4
        self.preferences.save()
        timestamp = int(datetime.now().timestamp())

        day_response = self.client.get(self.status_url, {"interest": "staff", "timestamp": timestamp, "view": "day"})
        month_response = self.client.get(
            self.status_url, {"interest": "staff", "timestamp": timestamp, "view": "month"}
        )

        self.assertEqual(len(day_response.context["days"]), 1)
        month_days = month_response.context["days"]
        self.assertEqual(month_days[0].day, 1)
        self.assertEqual(month_days[-1].month, month_days[0].month)
        self.assertEqual(len(month_days), (month_days[-1].date() - month_days[0].date()).days + 1)

    @override_settings(ALLOW_CONDITIONAL_URLS=True)
    def test_week_count_preference_is_editable_validated_and_persisted(self):
        preferences_url = reverse("user_preferences")
        response = self.client.get(preferences_url)
        form = response.context["form"]
        self.assertFalse(form.fields["staff_status_weeks_in_week_view"].disabled)
        self.assertContains(response, 'name="staff_status_weeks_in_week_view"')

        data = self.preference_form_data(form)
        data["staff_status_weeks_in_week_view"] = "5"
        invalid_response = self.client.post(preferences_url, data)
        self.assertIn("staff_status_weeks_in_week_view", invalid_response.context["form"].errors)
        self.preferences.refresh_from_db()
        self.assertEqual(self.preferences.staff_status_weeks_in_week_view, 1)

        data["staff_status_weeks_in_week_view"] = "4"
        valid_response = self.client.post(preferences_url, data)
        self.assertFalse(valid_response.context["form"].errors)
        self.preferences.refresh_from_db()
        self.assertEqual(self.preferences.staff_status_weeks_in_week_view, 4)

        data["staff_status_weeks_in_week_view"] = "0"
        zero_response = self.client.post(preferences_url, data)
        self.assertIn("staff_status_weeks_in_week_view", zero_response.context["form"].errors)

        with override_settings(ALLOW_CONDITIONAL_URLS=False):
            disabled_form = self.client.get(preferences_url).context["form"]
            self.assertTrue(disabled_form.fields["staff_status_weeks_in_week_view"].disabled)
            disabled_data = self.preference_form_data(disabled_form)
            disabled_data.pop("staff_status_view")
            disabled_data.pop("staff_status_weeks_in_week_view")
            disabled_response = self.client.post(preferences_url, disabled_data)
            self.assertFalse(disabled_response.context["form"].errors)
            self.preferences.refresh_from_db()
            self.assertEqual(self.preferences.staff_status_weeks_in_week_view, 4)

    @override_settings(ALLOW_CONDITIONAL_URLS=True)
    def test_week_count_is_only_available_to_any_part_of_staff(self):
        preferences_url = reverse("user_preferences")
        self.preferences.staff_status_weeks_in_week_view = 3
        self.preferences.save()

        role_fields = (
            "is_staff",
            "is_accounting_officer",
            "is_user_office",
            "is_facility_manager",
            "is_superuser",
        )
        for role_field in role_fields:
            with self.subTest(role_field=role_field):
                self.user.refresh_from_db()
                for field in role_fields:
                    setattr(self.user, field, field == role_field)
                self.user.save()

                preferences_response = self.client.get(preferences_url)
                self.assertFalse(
                    preferences_response.context["form"].fields["staff_status_weeks_in_week_view"].disabled
                )
                self.assertContains(preferences_response, 'name="staff_status_weeks_in_week_view"')

                status_response = self.request_week()
                self.assertEqual(len(status_response.context["days"]), 21)

    @override_settings(ALLOW_CONDITIONAL_URLS=True)
    def test_non_staff_cannot_display_or_change_saved_week_count(self):
        preferences_url = reverse("user_preferences")
        self.preferences.staff_status_weeks_in_week_view = 3
        self.preferences.save()
        self.user.is_staff = False
        self.user.save()

        preferences_response = self.client.get(preferences_url)
        self.assertTrue(preferences_response.context["form"].fields["staff_status_weeks_in_week_view"].disabled)
        self.assertNotContains(preferences_response, 'name="staff_status_weeks_in_week_view"')

        status_response = self.request_week()
        self.assertEqual(len(status_response.context["days"]), 7)
        start = status_response.context["days"][0].date()
        next_response = self.request_week(status_response.context["next"])
        self.assertEqual(next_response.context["days"][0].date(), start + timedelta(weeks=1))
        self.assertEqual(len(next_response.context["days"]), 7)

        form = preferences_response.context["form"]
        data = self.preference_form_data(form)
        data["staff_status_weeks_in_week_view"] = "12"
        forged_response = self.client.post(preferences_url, data)
        self.assertFalse(forged_response.context["form"].errors)
        self.preferences.refresh_from_db()
        self.assertEqual(self.preferences.staff_status_weeks_in_week_view, 3)

        data.pop("staff_status_weeks_in_week_view")
        omitted_response = self.client.post(preferences_url, data)
        self.assertFalse(omitted_response.context["form"].errors)
        self.preferences.refresh_from_db()
        self.assertEqual(self.preferences.staff_status_weeks_in_week_view, 3)

    @override_settings(ALLOW_CONDITIONAL_URLS=True)
    def test_user_and_staff_view_restrictions_use_any_part_of_staff(self):
        StatusDashboardCustomization.set("dashboard_staff_status_user_view", "day")
        StatusDashboardCustomization.set("dashboard_staff_status_staff_view", "week")
        self.preferences.staff_status_weeks_in_week_view = 3
        self.preferences.save()
        self.user.is_staff = False
        self.user.save()

        user_response = self.request_week()
        self.assertEqual(user_response.context["page_view"], "day")
        self.assertEqual(len(user_response.context["days"]), 1)

        self.user.is_staff = False
        self.user.is_accounting_officer = True
        self.user.save()
        staff_response = self.request_week()
        self.assertEqual(staff_response.context["page_view"], "week")
        self.assertEqual(len(staff_response.context["days"]), 7)

    @override_settings(ALLOW_CONDITIONAL_URLS=True)
    def test_multiple_weeks_require_future_and_month_access_unless_facility_manager(self):
        preferences_url = reverse("user_preferences")
        self.preferences.staff_status_weeks_in_week_view = 3
        self.preferences.save()

        restrictions = (
            ("future", "managers", ""),
            ("month", "", "week"),
            ("both", "managers", "week"),
        )
        for label, future_access, staff_view in restrictions:
            with self.subTest(restriction=label):
                StatusDashboardCustomization.set("dashboard_staff_status_check_future_status", future_access)
                StatusDashboardCustomization.set("dashboard_staff_status_staff_view", staff_view)
                self.user.is_facility_manager = False
                self.user.is_staff = True
                self.user.save()

                preferences_response = self.client.get(preferences_url)
                self.assertTrue(preferences_response.context["form"].fields["staff_status_weeks_in_week_view"].disabled)
                self.assertNotContains(preferences_response, 'name="staff_status_weeks_in_week_view"')
                self.assertEqual(len(self.request_week().context["days"]), 7)
                self.assertEqual(self.request_csv_week().status_code, 302)

        # Restoring both permissions makes the existing saved preference effective again.
        StatusDashboardCustomization.set("dashboard_staff_status_check_future_status", "")
        StatusDashboardCustomization.set("dashboard_staff_status_staff_view", "")
        restored_preferences = self.client.get(preferences_url)
        self.assertFalse(restored_preferences.context["form"].fields["staff_status_weeks_in_week_view"].disabled)
        self.assertEqual(len(self.request_week().context["days"]), 21)
        self.assertEqual(self.request_csv_week().status_code, 302)

        # Facility managers are exempt from staff-only future and view restrictions.
        StatusDashboardCustomization.set("dashboard_staff_status_check_future_status", "managers")
        StatusDashboardCustomization.set("dashboard_staff_status_staff_view", "week")
        self.user.is_facility_manager = True
        self.user.save()
        manager_preferences = self.client.get(preferences_url)
        self.assertFalse(manager_preferences.context["form"].fields["staff_status_weeks_in_week_view"].disabled)
        self.assertEqual(len(self.request_week().context["days"]), 21)
        manager_csv_response = self.request_csv_week()
        self.assertEqual(manager_csv_response.status_code, 200)
        self.assertEqual(len(next(csv.reader(StringIO(manager_csv_response.content.decode())))) - 1, 21)

    def test_absence_closure_and_csv_keys_use_full_dates(self):
        start = datetime(2025, 1, 1)
        end = datetime(2025, 3, 1)
        days = [start + timedelta(days=day_index) for day_index in range((end - start).days + 1)]
        self.staff_availability.saturday = True
        self.staff_availability.sunday = True
        self.staff_availability.save()
        self.user.is_facility_manager = True
        self.user.save()

        repeated_dates = self.repeated_dates_by_day(days)
        self.assertGreaterEqual(len(repeated_dates), 2)
        absence_dates = repeated_dates[0][:2]
        closure_dates = repeated_dates[1][:2]

        absence_types = [
            StaffAbsenceType.objects.create(name="First absence", description="First absence"),
            StaffAbsenceType.objects.create(name="Second absence", description="Second absence"),
        ]
        for absence_type, absence_date in zip(absence_types, absence_dates):
            StaffAbsence.objects.create(
                staff_member=self.staff_availability,
                absence_type=absence_type,
                start_date=absence_date,
                end_date=absence_date,
            )

        closures = [Closure.objects.create(name="First closure"), Closure.objects.create(name="Second closure")]
        for closure, closure_date in zip(closures, closure_dates):
            start_time = timezone.make_aware(datetime.combine(closure_date, time(9)))
            ClosureTime.objects.create(
                closure=closure,
                start_time=start_time,
                end_time=start_time + timedelta(hours=1),
            )

        absence_by_date = staff_absences_dict([self.staff_availability], days, start, end)[self.staff_availability.id]
        closure_by_date = closures_dict(days, start, end)
        self.assertEqual(
            {absence_date: absence_by_date[absence_date].absence_type for absence_date in absence_dates},
            {absence_dates[0]: absence_types[0], absence_dates[1]: absence_types[1]},
        )
        self.assertEqual(
            {closure_date: closure_by_date[closure_date].closure for closure_date in closure_dates},
            {closure_dates[0]: closures[0], closure_dates[1]: closures[1]},
        )

        request = RequestFactory().get("/")
        request.user = self.user
        csv_response = export_staff_status(
            request,
            [self.staff_availability],
            days,
            start,
            end,
            StatusDashboardCustomization.get("dashboard_staff_status_date_format"),
        )
        rows = list(csv.reader(StringIO(csv_response.content.decode())))
        self.assertEqual(len(rows[0]), len(days) + 1)
        staff_row = next(row for row in rows[1:] if row and row[0] == self.user.get_name())
        for absence_date, absence_type in zip(absence_dates, absence_types):
            day_index = next(index for index, day in enumerate(days) if day.date() == absence_date)
            self.assertTrue(staff_row[day_index + 1].startswith(absence_type.name))
        for closure_date, closure in zip(closure_dates, closures):
            day_index = next(index for index, day in enumerate(days) if day.date() == closure_date)
            self.assertEqual(staff_row[day_index + 1], f"Closed: {closure.name}")
