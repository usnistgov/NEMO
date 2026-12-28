from datetime import date

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from NEMO.models import OnboardingPhase, SafetyTraining, User
from NEMO.tests.test_utilities import NEMOTestCaseMixin, create_user_and_project
from NEMO.utilities import date_input_format


class UserChecklistsTestCase(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        self.training = SafetyTraining.objects.create(name="Chemical handling", display_order=1)
        self.other_training = SafetyTraining.objects.create(name="Fume hood", display_order=2)
        self.phase = OnboardingPhase.objects.create(name="Orientation", display_order=1)
        self.user = User.objects.create(username="jsmith", first_name="John", last_name="Smith", email="j@smith.com")
        self.admin = create_user_and_project(is_staff=True)[0]
        self.admin.is_superuser = True
        self.admin.save()
        self.login_as(self.admin)

    def save_user(self, user_id=None, **kwargs):
        data = {"username": "jsmith", "first_name": "John", "last_name": "Smith", "email": "j@smith.com"}
        url = reverse("create_or_modify_user", args=[user_id or self.user.id])
        return self.client.post(url, {**data, "is_active": "on", **kwargs})

    def training_dates(self, user=None):
        return dict((user or self.user).usersafetytraining_set.values_list("safety_training_id", "completion_date"))

    def test_save_completion_dates(self):
        day = date(2026, 3, 4)
        response = self.save_user(
            safety_trainings=[self.training.id, self.other_training.id],
            onboarding_phases=[self.phase.id],
            **{
                f"safety_trainings_completion_date_{self.training.id}": day.strftime(date_input_format),
                f"safety_trainings_completion_date_{self.other_training.id}": "",
                f"onboarding_phases_completion_date_{self.phase.id}": day.strftime(date_input_format),
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.training_dates(), {self.training.id: day, self.other_training.id: None})
        self.assertEqual(self.user.useronboardingphase_set.get().completion_date, day)
        # Dates are displayed on both pages
        response = self.client.get(reverse("create_or_modify_user", args=[self.user.id]))
        self.assertContains(response, f'value="{day.strftime(date_input_format)}"', count=2)
        self.assertContains(self.client.get(reverse("view_user", args=[self.user.id])), "2026")
        # Not sending the date leaves it alone, sending it blank clears it, removing the training removes it all
        self.save_user(safety_trainings=[self.training.id])
        self.assertEqual(self.training_dates(), {self.training.id: day})
        self.save_user(
            safety_trainings=[self.training.id], **{f"safety_trainings_completion_date_{self.training.id}": ""}
        )
        self.assertEqual(self.training_dates(), {self.training.id: None})
        self.save_user()
        self.assertEqual(self.training_dates(), {})

    def test_new_user(self):
        day = date(2026, 3, 4)
        self.assertEqual(self.client.get(reverse("create_or_modify_user", args=["new"])).status_code, 200)
        self.save_user(
            "new",
            username="new_user",
            safety_trainings=[self.training.id],
            **{f"safety_trainings_completion_date_{self.training.id}": day.strftime(date_input_format)},
        )
        self.assertEqual(self.training_dates(User.objects.get(username="new_user")), {self.training.id: day})

    def test_invalid_date(self):
        response = self.save_user(
            safety_trainings=[self.training.id],
            **{f"safety_trainings_completion_date_{self.training.id}": "not a date"},
        )
        self.assertContains(response, "Enter a valid date")
        self.assertContains(response, 'value="not a date"')
        self.assertEqual(self.training_dates(), {})

    def test_api_can_still_update_and_keeps_dates(self):
        day = date(2026, 3, 4)
        self.user.safety_trainings.add(self.training, through_defaults={"completion_date": day})
        response = self.client.patch(
            reverse("user-detail", args=[self.user.id]),
            {"safety_trainings": [self.training.id, self.other_training.id]},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.training_dates(), {self.training.id: day, self.other_training.id: None})

    def test_api_completion_dates(self):
        for name, item in (("safety_training", self.training), ("onboarding_phase", self.phase)):
            with self.subTest(name):
                basename = f"user{name.replace('_', '')}"
                data = {"user": self.user.id, name: item.id, "completion_date": "2026-03-04"}
                json = {"content_type": "application/json"}
                response = self.client.post(reverse(f"{basename}-list"), data, **json)
                self.assertEqual(response.status_code, 200, response.content)
                url = reverse(f"{basename}-detail", args=[response.json()["id"]])
                # The same item cannot be added twice
                self.assertEqual(self.client.post(reverse(f"{basename}-list"), data, **json).status_code, 400)
                response = self.client.patch(url, {"completion_date": "2026-05-06"}, **json)
                self.assertEqual(response.status_code, 200, response.content)
                # Filters use the date input format
                filters = {"completion_date__gte": date(2026, 5, 6).strftime(date_input_format)}
                response = self.client.get(reverse(f"{basename}-list"), filters)
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual([row[name] for row in response.json()], [item.id])
                # Ids by default on the user, through model when expanded, nested item when expanded further
                user_url = reverse("user-detail", args=[self.user.id])
                self.assertEqual(self.client.get(user_url).json()[f"{name}s"], [item.id])
                row = self.client.get(user_url, {"expand": f"{name}s"}).json()[f"{name}s"][0]
                self.assertEqual((row[name], row["completion_date"]), (item.id, "2026-05-06"))
                row = self.client.get(user_url, {"expand": f"{name}s.{name}"}).json()[f"{name}s"][0]
                self.assertEqual(row[name]["name"], item.name)
                self.assertEqual(self.client.delete(url).status_code, 204)

    def test_api_trainings_and_phases(self):
        json = {"content_type": "application/json"}
        for basename in ("safetytraining", "onboardingphase"):
            with self.subTest(basename):
                list_url = reverse(f"{basename}-list")
                response = self.client.post(list_url, {"name": "New item", "display_order": 5}, **json)
                self.assertEqual(response.status_code, 200, response.content)
                url = reverse(f"{basename}-detail", args=[response.json()["id"]])
                self.assertEqual(self.client.patch(url, {"name": "Renamed"}, **json).status_code, 200)
                response = self.client.get(list_url, {"name": "Renamed"})
                self.assertEqual([row["display_order"] for row in response.json()], [5])
                self.assertEqual(self.client.delete(url).status_code, 204)
                self.login_as_user()
                self.assertEqual(self.client.get(list_url).status_code, 403)
                self.login_as(self.admin)

    def test_api_completion_dates_permissions(self):
        self.login_as_user()
        for basename in ("usersafetytraining", "useronboardingphase"):
            self.assertEqual(self.client.get(reverse(f"{basename}-list")).status_code, 403)

    def test_admin_page(self):
        self.user.safety_trainings.add(self.training)
        response = self.client.get(reverse("admin:NEMO_user_change", args=[self.user.id]))
        self.assertContains(response, "usersafetytraining_set-0-completion_date")
        self.assertContains(response, "useronboardingphase_set-TOTAL_FORMS")


class UserChecklistsMigrationTestCase(TransactionTestCase):
    before = [("NEMO", "0164_facility_managers_can_review_requests")]
    after = [("NEMO", "0165_user_checklists_completion_date")]

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_existing_data_is_kept(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        apps = executor.loader.project_state(self.before).apps
        user = apps.get_model("NEMO", "User").objects.create(
            username="old", first_name="O", last_name="L", email="o@l.c"
        )
        training = apps.get_model("NEMO", "SafetyTraining").objects.create(name="Old", display_order=1)
        phase = apps.get_model("NEMO", "OnboardingPhase").objects.create(name="Old", display_order=1)
        user.safety_trainings.add(training)
        user.onboarding_phases.add(phase)

        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        apps = executor.loader.project_state(self.after).apps
        row = apps.get_model("NEMO", "UserSafetyTraining").objects.get()
        self.assertEqual((row.user_id, row.safety_training_id, row.completion_date), (user.pk, training.pk, None))
        row = apps.get_model("NEMO", "UserOnboardingPhase").objects.get()
        self.assertEqual((row.user_id, row.onboarding_phase_id, row.completion_date), (user.pk, phase.pk, None))

        # And it can be reversed without losing the relationships
        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        apps = executor.loader.project_state(self.before).apps
        self.assertEqual(apps.get_model("NEMO", "User").objects.get().safety_trainings.count(), 1)
