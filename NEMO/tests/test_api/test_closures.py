from datetime import timedelta

from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from NEMO.models import Area, Closure, ClosureTime, PhysicalAccessLevel
from NEMO.tests.test_utilities import NEMOTestCaseMixin


class ClosuresAPITestCase(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        self.user = self.login_as_user()
        self.closures_url = reverse("closure-list")
        self.closure_times_url = reverse("closuretime-list")
        self.area = Area.objects.create(name="Closure test area")
        self.access_level = PhysicalAccessLevel.objects.create(
            name="Closure test access", area=self.area, schedule=PhysicalAccessLevel.Schedule.ALWAYS
        )

    def grant_permissions(self, model, *actions):
        permissions = Permission.objects.filter(
            content_type__app_label="NEMO",
            content_type__model=model._meta.model_name,
            codename__in=[f"{action}_{model._meta.model_name}" for action in actions],
        )
        self.user.user_permissions.add(*permissions)

    @staticmethod
    def results(response):
        if isinstance(response.data, dict) and "results" in response.data:
            return response.data["results"]
        return response.data

    def test_closure_crud_and_relationship_expansion(self):
        response = self.client.get(self.closures_url)
        self.assertEqual(response.status_code, 403)
        self.grant_permissions(Closure, "view")
        response = self.client.get(self.closures_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.results(response)), 0)

        data = {
            "name": "Maintenance closure",
            "staff_absent": False,
            "notify_managers_last_occurrence": False,
            "physical_access_levels": [self.access_level.id],
        }
        response = self.client.post(self.closures_url, data, content_type="application/json")
        self.assertEqual(response.status_code, 403)
        self.grant_permissions(Closure, "add")
        response = self.client.post(self.closures_url, data, content_type="application/json")
        self.assertEqual(response.status_code, 200, response.data)
        closure_id = response.data["id"]
        self.assertEqual(response.data["physical_access_levels"], [self.access_level.id])
        self.assertEqual(response.data["closure_times"], [])

        start_time = timezone.now()
        closure_time = ClosureTime.objects.create(
            closure_id=closure_id, start_time=start_time, end_time=start_time + timedelta(hours=2)
        )
        detail_url = reverse("closure-detail", args=[closure_id])
        response = self.client.get(detail_url, {"expand": "physical_access_levels,closure_times"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["physical_access_levels"][0]["id"], self.access_level.id)
        self.assertEqual(response.data["closure_times"][0]["id"], closure_time.id)

        response = self.client.patch(detail_url, {"name": "Updated maintenance"}, content_type="application/json")
        self.assertEqual(response.status_code, 403)
        self.grant_permissions(Closure, "change")
        response = self.client.patch(detail_url, {"name": "Updated maintenance"}, content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["name"], "Updated maintenance")

        response = self.client.delete(detail_url)
        self.assertEqual(response.status_code, 403)
        self.grant_permissions(Closure, "delete")
        response = self.client.delete(detail_url)
        self.assertEqual(response.status_code, 204)

    def test_closure_time_crud_validation_and_parent_expansion(self):
        closure = Closure.objects.create(name="Time API closure")
        self.grant_permissions(ClosureTime, "view")
        response = self.client.get(self.closure_times_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.results(response)), 0)

        now = timezone.now()
        invalid_data = {
            "closure": closure.id,
            "start_time": now.isoformat(),
            "end_time": (now - timedelta(hours=1)).isoformat(),
        }
        response = self.client.post(self.closure_times_url, invalid_data, content_type="application/json")
        self.assertEqual(response.status_code, 403)
        self.grant_permissions(ClosureTime, "add")
        response = self.client.post(self.closure_times_url, invalid_data, content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("end_time", response.data)

        valid_data = {
            "closure": closure.id,
            "start_time": now.isoformat(),
            "end_time": (now + timedelta(hours=2)).isoformat(),
        }
        response = self.client.post(self.closure_times_url, valid_data, content_type="application/json")
        self.assertEqual(response.status_code, 200, response.data)
        closure_time_id = response.data["id"]
        detail_url = reverse("closuretime-detail", args=[closure_time_id])
        response = self.client.get(detail_url, {"expand": "closure"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["closure"]["name"], closure.name)

        invalid_update = {"end_time": (now - timedelta(minutes=1)).isoformat()}
        response = self.client.patch(detail_url, invalid_update, content_type="application/json")
        self.assertEqual(response.status_code, 403)
        self.grant_permissions(ClosureTime, "change")
        response = self.client.patch(detail_url, invalid_update, content_type="application/json")
        self.assertEqual(response.status_code, 400)
        valid_update = {"end_time": (now + timedelta(hours=3)).isoformat()}
        response = self.client.patch(detail_url, valid_update, content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ClosureTime.objects.get(pk=closure_time_id).end_time, now + timedelta(hours=3))

        response = self.client.delete(detail_url)
        self.assertEqual(response.status_code, 403)
        self.grant_permissions(ClosureTime, "delete")
        response = self.client.delete(detail_url)
        self.assertEqual(response.status_code, 204)

    def test_closure_and_time_filters_and_independent_permissions(self):
        first_closure = Closure.objects.create(name="Maintenance west", staff_absent=False)
        first_closure.physical_access_levels.add(self.access_level)
        second_closure = Closure.objects.create(name="Maintenance east")
        start_time = timezone.now()
        first_time = ClosureTime.objects.create(
            closure=first_closure, start_time=start_time, end_time=start_time + timedelta(hours=1)
        )
        ClosureTime.objects.create(
            closure=second_closure,
            start_time=start_time - timedelta(days=1),
            end_time=start_time - timedelta(days=1) + timedelta(hours=1),
        )

        self.grant_permissions(Closure, "view")
        response = self.client.get(self.closures_url, {"name__icontains": "maintenance"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.results(response)), 2)
        response = self.client.get(
            self.closures_url,
            {"physical_access_levels": self.access_level.id, "staff_absent": "false"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual([closure["id"] for closure in self.results(response)], [first_closure.id])

        response = self.client.get(self.closure_times_url)
        self.assertEqual(response.status_code, 403)
        self.grant_permissions(ClosureTime, "view")
        response = self.client.get(
            self.closure_times_url,
            {"closure": first_closure.id, "start_time__gte": start_time.isoformat()},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual([closure_time["id"] for closure_time in self.results(response)], [first_time.id])
