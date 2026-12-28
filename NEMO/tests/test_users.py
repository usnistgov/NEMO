from urllib.parse import parse_qs, urlparse

from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from NEMO.models import User
from NEMO.tests.test_utilities import NEMOTestCaseMixin, create_user_and_project
from NEMO.views.customization import UserCustomization


class UserTestCase(NEMOTestCaseMixin, TestCase):

    def test_view_user_profile(self):
        customer, customer_project = create_user_and_project()
        other_customer = User.objects.create(
            username="jsmith", first_name="John", last_name="Smith", training_required=False
        )
        self.login_as(customer)
        # Cannot see one's profile if the feature is disabled
        UserCustomization.set("user_allow_profile_view", "")
        response = self.client.get(reverse("user_profile"))
        self.assertEqual(response.status_code, 400)
        # Now it should work
        UserCustomization.set("user_allow_profile_view", "enabled")
        response = self.client.get(reverse("user_profile"))
        self.assertEqual(response.status_code, 200)
        # Cannot see someone else's user page
        response = self.client.get(reverse("view_user", args=[other_customer.id]), follow=True)
        self.assert_response_is_landing_page(response)
        # Except if staff
        self.login_as_staff()
        response = self.client.get(reverse("view_user", args=[other_customer.id]))
        self.assertEqual(response.status_code, 200)

    def test_impersonate_user(self):
        admin = create_user_and_project(is_staff=True)[0]
        admin.is_superuser = True
        admin.save()
        manager = create_user_and_project(is_staff=True)[0]
        manager.is_facility_manager = True
        manager.user_permissions.add(Permission.objects.get(codename="can_impersonate_users"))
        manager.save()
        staff = create_user_and_project(is_staff=True)[0]
        staff.user_permissions.add(Permission.objects.get(codename="can_impersonate_users"))
        staff.save()
        user = create_user_and_project()[0]
        user_2 = create_user_and_project()[0]
        # 1 admin can impersonate anyone
        self.login_as(admin)
        response = self.client.post(reverse("impersonate"), data={"user_id": manager.id})
        self.assertEqual(response.status_code, 302)
        # 2 facility manager can impersonate anyone except admins
        self.login_as(manager)
        response = self.client.post(reverse("impersonate"), data={"user_id": manager.id})
        self.assertEqual(response.status_code, 302)
        response = self.client.post(reverse("impersonate"), data={"user_id": admin.id})
        self.assertEqual(response.status_code, 403)
        # 3 staff can impersonate only regular users
        self.login_as(staff)
        response = self.client.post(reverse("impersonate"), data={"user_id": admin.id})
        self.assertEqual(response.status_code, 403)
        response = self.client.post(reverse("impersonate"), data={"user_id": manager.id})
        self.assertEqual(response.status_code, 403)
        response = self.client.post(reverse("impersonate"), data={"user_id": staff.id})
        self.assertEqual(response.status_code, 403)
        response = self.client.post(reverse("impersonate"), data={"user_id": user.id})
        self.assertEqual(response.status_code, 302)
        # 4 user cannot impersonate anyone unless he has permission
        self.login_as(user)
        response = self.client.post(reverse("impersonate"), data={"user_id": user_2.id})
        self.assertEqual(response.status_code, 403)
        user.user_permissions.add(Permission.objects.get(codename="can_impersonate_users"))
        user.save()
        response = self.client.post(reverse("impersonate"), data={"user_id": user_2.id})
        self.assertEqual(response.status_code, 302)

    def test_impersonate_requires_login(self):
        session = self.client.session
        session["anonymous_state"] = "preserved"
        session.save()
        session_data = dict(self.client.session)

        for request in (
            lambda: self.client.get(reverse("impersonate")),
            lambda: self.client.post(reverse("impersonate"), data={"user_id": 1}),
        ):
            response = request()
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.url, f"{reverse('login')}?next={reverse('impersonate')}")
            self.assertEqual(dict(self.client.session), session_data)

    def test_unimpersonate_requires_login(self):
        session = self.client.session
        session["impersonate_id"] = 1
        session["impersonated_user"] = "Test User"
        session.save()
        session_data = dict(self.client.session)

        response = self.client.get(f"{reverse('impersonate')}?unimpersonate")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlparse(response.url).path, reverse("login"))
        self.assertEqual(parse_qs(urlparse(response.url).query)["next"], [f"{reverse('impersonate')}?unimpersonate"])
        self.assertEqual(dict(self.client.session), session_data)

    def test_impersonate_rejects_invalid_user_id(self):
        admin = create_user_and_project(is_staff=True)[0]
        admin.is_superuser = True
        admin.save()
        self.login_as(admin)
        self.client.raise_request_exception = False

        for data in ({}, {"user_id": "not-an-id"}):
            response = self.client.post(reverse("impersonate"), data=data)
            self.assertEqual(response.status_code, 400)

    def test_impersonate_returns_not_found_for_unknown_user(self):
        admin = create_user_and_project(is_staff=True)[0]
        admin.is_superuser = True
        admin.save()
        self.login_as(admin)
        self.client.raise_request_exception = False

        response = self.client.post(reverse("impersonate"), data={"user_id": 99999999})

        self.assertEqual(response.status_code, 404)
