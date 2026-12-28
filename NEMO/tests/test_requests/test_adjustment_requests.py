from calendar import monthrange
from datetime import datetime
from unittest.mock import patch

from dateutil.relativedelta import relativedelta
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from NEMO.models import (
    Account,
    AdjustmentRequest,
    Consumable,
    ConsumableWithdraw,
    Notification,
    Project,
    RequestMessage,
    RequestStatus,
    Tool,
    TrainingSession,
    UsageEvent,
    User,
)
from NEMO.tests.test_utilities import NEMOTestCaseMixin, create_user_and_project
from NEMO.utilities import RecurrenceFrequency, beginning_of_next_day, beginning_of_the_day, date_input_format
from NEMO.views.adjustment_requests import authorized_charge
from NEMO.views.customization import AdjustmentRequestsCustomization


class AdjustmentRequestTestCase(NEMOTestCaseMixin, TestCase):
    def setUp(self) -> None:
        AdjustmentRequestsCustomization.set("adjustment_requests_enabled", "enabled")

    def test_authorized_charge_accepts_other_billable_types(self):
        user, project = create_user_and_project()
        training = TrainingSession.objects.create(
            trainer=user, trainee=user, project=project, tool=Tool.objects.create(name="tool"), duration=30, type=0
        )
        training_type = ContentType.objects.get_for_model(training)
        with patch.object(TrainingSession, "can_be_adjusted", return_value=True):
            self.assertEqual(authorized_charge(training_type.id, training.id, user, None), training)
        self.assertEqual(authorized_charge(training_type.id, training.id, user, training), training)
        self.assertIsNone(authorized_charge(training_type.id, training.id, user, None))
        self.assertIsNone(authorized_charge(ContentType.objects.get_for_model(user).id, user.id, user, None))

    def test_charge_and_request_authorization(self):
        AdjustmentRequestsCustomization.set("adjustment_requests_tool_usage_enabled", "enabled")
        owner, project = create_user_and_project()
        attacker = User.objects.create(username="attacker", first_name="Attack", last_name="User")
        tool = Tool.objects.create(name="tool")
        charge = UsageEvent.objects.create(
            user=owner,
            operator=owner,
            project=project,
            tool=tool,
            start=timezone.now() - relativedelta(hours=1),
            end=timezone.now(),
        )
        charge_type = ContentType.objects.get_for_model(charge)
        existing = AdjustmentRequest.objects.create(creator=owner, description="private description", item=charge)
        self.login_as(owner)
        self.assertEqual(self.client.get(reverse("edit_adjustment_request", args=[existing.id])).status_code, 200)
        self.assertEqual(
            self.client.get(reverse("create_adjustment_request", args=[charge_type.id, charge.id])).status_code, 200
        )
        self.login_as(attacker)
        for method in (self.client.get, self.client.post):
            self.assertEqual(method(reverse("edit_adjustment_request", args=[existing.id])).status_code, 400)
            self.assertEqual(
                method(reverse("create_adjustment_request", args=[charge_type.id, charge.id])).status_code, 400
            )
        data = {"item_type": charge_type.id, "item_id": charge.id, "description": "forged", "waive": "on"}
        response = self.client.post(reverse("create_adjustment_request"), data)
        self.assertEqual(response.status_code, 400)
        own_request = AdjustmentRequest.objects.create(creator=attacker, description="own request")
        self.assertEqual(
            self.client.get(
                reverse("edit_adjustment_request", args=[own_request.id, charge_type.id, charge.id])
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(reverse("edit_adjustment_request", args=[own_request.id]), data).status_code, 400
        )
        own_request.refresh_from_db()
        self.assertIsNone(own_request.item)
        self.assertEqual(AdjustmentRequest.objects.count(), 2)

    def create_managed_charge(self):
        AdjustmentRequestsCustomization.set("adjustment_requests_tool_usage_enabled", "enabled")
        customer, project = create_user_and_project()
        charge = UsageEvent.objects.create(
            user=customer,
            operator=customer,
            project=project,
            tool=Tool.objects.create(name="managed tool"),
            start=timezone.now() - relativedelta(hours=1),
            end=timezone.now(),
        )
        pi = User.objects.create(username="pi", first_name="Project", last_name="Manager")
        pi.managed_projects.add(project)
        account_manager = User.objects.create(username="account_manager", first_name="Account", last_name="Manager")
        account_manager.managed_accounts.add(project.account)
        return customer, project, charge, pi, account_manager

    @staticmethod
    def charge_data(charge, **kwargs):
        content_type = ContentType.objects.get_for_model(charge)
        return {"item_type": content_type.id, "item_id": charge.id, "description": "on behalf", **kwargs}

    def test_managers_can_request_adjustment_for_managed_charges(self):
        customer, project, charge, pi, account_manager = self.create_managed_charge()
        unrelated = User.objects.create(username="unrelated", first_name="Unrelated", last_name="Manager")
        other_account = Account.objects.create(name="unrelated account")
        unrelated.managed_projects.add(Project.objects.create(name="unrelated project", account=other_account))
        unrelated.managed_accounts.add(other_account)
        data = self.charge_data(charge)
        url = reverse("create_adjustment_request", args=[data["item_type"], charge.id])
        for manager in (pi, account_manager):
            self.login_as(manager)
            self.assertEqual(self.client.get(url).status_code, 200)
            response = self.client.post(reverse("create_adjustment_request"), data)
            self.assertRedirects(response, reverse("user_requests", args=["adjustment"]), fetch_redirect_response=False)
            adjustment_request = AdjustmentRequest.objects.get(creator=manager)
            self.assertEqual(adjustment_request.item, charge)
            adjustment_request.delete()
        self.login_as(unrelated)
        self.assertEqual(self.client.get(url).status_code, 400)
        self.assertEqual(self.client.post(reverse("create_adjustment_request"), data).status_code, 400)
        self.assertFalse(AdjustmentRequest.objects.exists())

    def test_only_one_request_per_charge(self):
        customer, project, charge, pi, account_manager = self.create_managed_charge()
        data = self.charge_data(charge)
        existing = AdjustmentRequest.objects.create(creator=customer, description="mine", item=charge)
        for user in (customer, pi, account_manager):
            self.login_as(user)
            response = self.client.post(reverse("create_adjustment_request"), data)
            self.assertContains(response, "An adjustment request already exists for this charge.")
        # switching another request to that charge is not allowed either
        general = AdjustmentRequest.objects.create(creator=pi, description="general")
        self.login_as(pi)
        response = self.client.post(reverse("edit_adjustment_request", args=[general.id]), data)
        self.assertContains(response, "An adjustment request already exists for this charge.")
        self.assertEqual(AdjustmentRequest.objects.count(), 2)
        # the existing request can still be edited
        self.login_as(customer)
        response = self.client.post(reverse("edit_adjustment_request", args=[existing.id]), data)
        self.assertEqual(response.status_code, 302)
        # once deleted, a new request can be made
        AdjustmentRequest.objects.filter(id=existing.id).update(deleted=True)
        self.login_as(pi)
        self.assertEqual(self.client.post(reverse("create_adjustment_request"), data).status_code, 302)

    def test_usage_button_disabled_for_everyone(self):
        customer, project, charge, pi, account_manager = self.create_managed_charge()
        message = "An adjustment request already exists for this charge"
        today = timezone.localdate()
        params = {
            "start": (today - relativedelta(days=2)).strftime(date_input_format),
            "end": (today + relativedelta(days=1)).strftime(date_input_format),
            "show_only_my_usage": "disabled",
        }
        for exists in (False, True):
            if exists:
                AdjustmentRequest.objects.create(creator=pi, description="on behalf", item=charge)
            for user in (customer, pi, account_manager):
                self.login_as(user)
                response = self.client.get(reverse("user_usage"), params)
                self.assertContains(response, "Request an adjustment")
                (self.assertContains if exists else self.assertNotContains)(response, message)

    def test_new_project_choices(self):
        customer, project, charge, pi, account_manager = self.create_managed_charge()
        same_account = Project.objects.create(name="same account", account=project.account)
        private = Project.objects.create(name="private", account=Account.objects.create(name="private account"))
        not_customer = Project.objects.create(name="not customer", account=project.account)
        customer.projects.add(same_account, private)
        pi.managed_projects.add(not_customer)
        url = reverse("create_adjustment_request", args=[self.charge_data(charge)["item_type"], charge.id])
        expected = {
            customer: {project, same_account, private},
            pi: {project},
            account_manager: {project, same_account},
        }
        for user, projects in expected.items():
            self.login_as(user)
            self.assertEqual(set(self.client.get(url).context["customer_projects"]), projects)
            for new_project in (same_account, private, not_customer):
                data = self.charge_data(charge, new_project=new_project.id)
                response = self.client.post(reverse("create_adjustment_request"), data)
                if new_project in projects:
                    self.assertEqual(response.status_code, 302)
                    adjustment_request = AdjustmentRequest.objects.get()
                    self.assertEqual(adjustment_request.new_project, new_project)
                    adjustment_request.delete()
                else:
                    self.assertContains(response, "You are not allowed to select this project.")
                    self.assertFalse(AdjustmentRequest.objects.exists())

    def test_reviewer_can_select_any_customer_project(self):
        customer, project, charge, pi, account_manager = self.create_managed_charge()
        private = Project.objects.create(name="private", account=Account.objects.create(name="private account"))
        customer.projects.add(private)
        reviewer = User.objects.create(
            username="reviewer", first_name="Facility", last_name="Manager", is_facility_manager=True
        )
        adjustment_request = AdjustmentRequest.objects.create(creator=pi, description="on behalf", item=charge)
        data = self.charge_data(charge, new_project=private.id)
        self.login_as(reviewer)
        url = reverse("edit_adjustment_request", args=[adjustment_request.id])
        self.assertEqual(self.client.post(url, data).status_code, 302)
        adjustment_request.refresh_from_db()
        self.assertEqual(adjustment_request.new_project, private)
        # the manager can still edit the request without having to change the reviewer's choice
        self.login_as(pi)
        self.assertEqual(self.client.post(url, data).status_code, 302)

    def test_enable_adjustment_requests(self):
        AdjustmentRequestsCustomization.set("adjustment_requests_enabled", "")
        self.login_as_user()
        response = self.client.get(reverse("adjustment_requests", args=[0]))
        self.assertContains(response, "not enabled", status_code=400)

    def test_enable_adjustment_requests_reviewers_only(self):
        AdjustmentRequestsCustomization.set("adjustment_requests_enabled", "reviewers_only")
        self.login_as_user()
        response = self.client.get(reverse("adjustment_requests", args=[0]))
        self.assertContains(response, "not enabled", status_code=400)
        tool = Tool.objects.create(name="tool")
        user = User.objects.create(username="test", first_name="t", last_name="e")
        tool.adjustment_request_reviewers.add(user)
        self.login_as(user)
        response = self.client.get(reverse("adjustment_requests", args=[0]))
        self.assertTrue(response.status_code == 200)

    def test_create_request(self):
        user, project = create_user_and_project()
        adjustment_request = AdjustmentRequest()
        self.validate_model_error(adjustment_request, ["creator", "description"])
        adjustment_request.creator = user
        # need a description
        adjustment_request.description = "some description"
        adjustment_request.full_clean()
        adjustment_request.description = ""
        self.validate_model_error(adjustment_request, ["description"])
        adjustment_request.description = "some description"
        # now try with a charge
        start = timezone.now() - relativedelta(hours=1)
        usage_event = UsageEvent.objects.create(
            user=user,
            operator=user,
            project=project,
            tool=Tool.objects.create(name="tool"),
            start=start,
            end=timezone.now(),
        )
        adjustment_request.item = usage_event
        adjustment_request.new_start = usage_event.start
        adjustment_request.new_end = usage_event.end
        adjustment_request.new_start = usage_event.start - relativedelta(minutes=5)
        adjustment_request.full_clean()
        adjustment_request.save()
        self.assertEqual(adjustment_request.status, RequestStatus.PENDING)

    def test_new_time_validation(self):
        user, project = create_user_and_project()
        start = timezone.now() - relativedelta(hours=1)
        end = timezone.now() - relativedelta(minutes=1)
        usage_event = UsageEvent.objects.create(
            user=user,
            operator=user,
            project=project,
            tool=Tool.objects.create(name="tool"),
            start=start,
            end=end,
        )
        # this request is never saved, so the "already adjusted" check never kicks in
        adjustment_request = AdjustmentRequest(creator=user, description="some description")
        adjustment_request.item = usage_event
        # both times in the past, new start before new end => valid
        adjustment_request.new_start = start - relativedelta(minutes=5)
        adjustment_request.new_end = end - relativedelta(minutes=5)
        adjustment_request.full_clean()
        # new start in the future
        adjustment_request.new_start = timezone.now() + relativedelta(hours=1)
        self.validate_model_error(adjustment_request, ["new_start"])
        # new end in the future
        adjustment_request.new_start = start
        adjustment_request.new_end = timezone.now() + relativedelta(hours=1)
        self.validate_model_error(adjustment_request, ["new_end"])
        # new start after (or equal to) new end, both in the past
        adjustment_request.new_end = start
        self.validate_model_error(adjustment_request, ["new_end"])
        adjustment_request.new_start = end
        adjustment_request.new_end = start
        self.validate_model_error(adjustment_request, ["new_end"])
        # only new start, set after the charge's end
        adjustment_request.new_end = None
        adjustment_request.new_start = end + relativedelta(seconds=30)
        self.validate_model_error(adjustment_request, ["new_start"])
        adjustment_request.new_start = start - relativedelta(minutes=5)
        adjustment_request.full_clean()
        # only new end, set before the charge's start
        adjustment_request.new_start = None
        adjustment_request.new_end = start - relativedelta(minutes=5)
        self.validate_model_error(adjustment_request, ["new_end"])
        adjustment_request.new_end = end - relativedelta(minutes=5)
        adjustment_request.full_clean()
        # waiving the charge skips the new time validation altogether
        adjustment_request.waive = True
        adjustment_request.new_start = timezone.now() + relativedelta(hours=1)
        adjustment_request.new_end = None
        adjustment_request.full_clean()

    def test_new_quantity_validation_and_waive(self):
        user, project = create_user_and_project()
        consumable = Consumable.objects.create(name="Sample Consumable", quantity=100)
        withdraw = ConsumableWithdraw.objects.create(
            customer=user, merchant=user, project=project, consumable=consumable, quantity=2
        )
        content_type = ContentType.objects.get_for_model(withdraw)

        # Model validation with new_quantity = 0 and waive = False should fail
        adjustment_request = AdjustmentRequest(creator=user, description="test description", item=withdraw)
        adjustment_request.new_quantity = 0
        self.validate_model_error(adjustment_request, ["new_quantity"])

        # When waive = True, new_quantity = 0 should pass validation and save without error
        adjustment_request.waive = True
        adjustment_request.full_clean()
        adjustment_request.save()
        self.assertIsNone(adjustment_request.new_quantity)
        self.assertTrue(adjustment_request.waive)

        # Form / View submission test:
        self.login_as(user)
        # 1. Posting new_quantity=0 without waive should return a form error
        AdjustmentRequest.objects.all().delete()
        response = self.client.post(
            reverse("create_adjustment_request"),
            data={
                "item_type": content_type.id,
                "item_id": withdraw.id,
                "description": "request zero quantity",
                "new_quantity": 0,
            },
        )
        self.assertFormError(response.context["form"], "new_quantity", "The quantity must be greater than zero")

        # 2. Posting new_quantity=0 with waive="waive" should succeed and create the request
        AdjustmentRequest.objects.all().delete()
        response = self.client.post(
            reverse("create_adjustment_request"),
            data={
                "item_type": content_type.id,
                "item_id": withdraw.id,
                "description": "waive consumable withdrawal",
                "new_quantity": 0,
                "waive": "waive",
            },
        )
        self.assertRedirects(response, reverse("user_requests", args=["adjustment"]))
        created_request = AdjustmentRequest.objects.get(item_type=content_type, item_id=withdraw.id)
        self.assertTrue(created_request.waive)
        self.assertIsNone(created_request.new_quantity)

    def test_notification_created(self):
        # Test that new adjustment request => reviewers are notified (here just managers)
        reviewer = User.objects.create(
            username="test_manager", first_name="Managy", last_name="McManager", is_facility_manager=True
        )
        self.login_as_user()
        data = {
            "description": "some adjustment request",
        }
        self.client.post(reverse("create_adjustment_request"), data=data)
        self.assertTrue(
            Notification.objects.filter(user=reviewer, notification_type=Notification.Types.ADJUSTMENT_REQUEST).exists()
        )

    def test_delete_request(self):
        user, project = create_user_and_project()
        adjustment_request = AdjustmentRequest()
        adjustment_request.creator = user
        adjustment_request.description = "some adjustment request"
        adjustment_request.save()
        self.login_as_user()
        response = self.client.get(reverse("delete_adjustment_request", args=[adjustment_request.id]))
        # different user cannot delete
        self.assertContains(response, "You are not allowed to delete a request you", status_code=400)
        self.login_as(user)
        adjustment_request.status = RequestStatus.APPROVED
        adjustment_request.save()
        response = self.client.get(reverse("delete_adjustment_request", args=[adjustment_request.id]))
        # cannot delete non pending request
        self.assertContains(
            response, "You are not allowed to delete a request that was already completed", status_code=400
        )
        adjustment_request.status = RequestStatus.PENDING
        adjustment_request.save()
        response = self.client.get(reverse("delete_adjustment_request", args=[adjustment_request.id]))
        self.assertRedirects(response, reverse("user_requests", args=["adjustment"]))
        self.assertTrue(AdjustmentRequest.objects.get(id=adjustment_request.id).deleted)

    def test_approve_request(self):
        self.review_request(approve_request="Approve")

    def test_deny_request(self):
        self.review_request(deny_request="Deny")

    def review_request(self, approve_request="", deny_request=""):
        reviewer = User.objects.create(username="manager", first_name="", last_name="Manager", is_facility_manager=True)
        user, project = create_user_and_project()
        self.login_as(user)
        data = {
            "description": "some adjustment request",
        }
        self.client.post(reverse("create_adjustment_request"), data=data)
        adjustment_request = AdjustmentRequest.objects.first()
        # Notification exists
        self.assertTrue(
            Notification.objects.filter(
                notification_type=Notification.Types.ADJUSTMENT_REQUEST, object_id=adjustment_request.id
            ).exists()
        )
        self.login_as_user()
        data = {"description": adjustment_request.description}
        if approve_request:
            data["approve_request"] = approve_request
        if deny_request:
            data["deny_request"] = deny_request
        response = self.client.post(reverse("edit_adjustment_request", args=[adjustment_request.id]), data=data)
        # regular user cannot edit request they didn't create
        self.assertContains(response, "You are not allowed to edit this request.", status_code=400)
        staff = self.login_as_staff()
        response = self.client.post(reverse("edit_adjustment_request", args=[adjustment_request.id]), data=data)
        # regular staff cannot either
        self.assertContains(response, "You are not allowed to edit this request.", status_code=400)
        # reviewer can
        self.login_as(reviewer)
        response = self.client.post(reverse("edit_adjustment_request", args=[adjustment_request.id]), data=data)
        self.assertRedirects(response, reverse("user_requests", args=["adjustment"]))
        adjustment_request = AdjustmentRequest.objects.get(id=adjustment_request.id)
        status = RequestStatus.APPROVED if approve_request else RequestStatus.DENIED
        self.assertEqual(adjustment_request.status, status)
        # Notification doesn't exist anymore (for reviewer)
        self.assertFalse(
            Notification.objects.filter(
                user=reviewer, notification_type=Notification.Types.ADJUSTMENT_REQUEST, object_id=adjustment_request.id
            ).exists()
        )

    def test_reply(self):
        user, project = create_user_and_project()
        adjustment_request = AdjustmentRequest()
        adjustment_request.creator = user
        adjustment_request.description = "some adjustment request"
        adjustment_request.save()
        self.login_as_user()
        data = {"reply_content": "this is a reply"}
        response = self.client.post(reverse("adjustment_request_reply", args=[adjustment_request.id]), data=data)
        self.assertContains(
            response, "Only the creator and reviewers can reply to adjustment requests", status_code=400
        )
        staff = self.login_as_staff()
        response = self.client.post(reverse("adjustment_request_reply", args=[adjustment_request.id]), data=data)
        self.assertContains(
            response, "Only the creator and reviewers can reply to adjustment requests", status_code=400
        )
        staff.is_facility_manager = True
        staff.save()
        response = self.client.post(reverse("adjustment_request_reply", args=[adjustment_request.id]), data=data)
        self.assertRedirects(response, reverse("user_requests", args=["adjustment"]))
        # check that the message exists and the creator was notified
        self.assertTrue(
            RequestMessage.objects.filter(
                object_id=adjustment_request.id, author=staff, content="this is a reply"
            ).exists()
        )
        self.assertTrue(
            Notification.objects.filter(
                user=user, notification_type=Notification.Types.ADJUSTMENT_REQUEST_REPLY
            ).exists()
        )
        # author doesn't get notification of his own reply
        self.assertFalse(
            Notification.objects.filter(
                user=staff, notification_type=Notification.Types.ADJUSTMENT_REQUEST_REPLY
            ).exists()
        )
        # now creator replies too
        self.client.post(
            reverse("adjustment_request_reply", args=[adjustment_request.id]), data={"reply_content": "another reply"}
        )
        self.assertTrue(
            Notification.objects.filter(
                user=user, notification_type=Notification.Types.ADJUSTMENT_REQUEST_REPLY
            ).exists()
        )
        # Cannot reply if the request is already completed
        adjustment_request.status = RequestStatus.APPROVED
        adjustment_request.save()
        response = self.client.post(
            reverse("adjustment_request_reply", args=[adjustment_request.id]), data={"reply_content": "another one"}
        )
        self.assertContains(response, "Replies are only allowed on PENDING requests", status_code=400)

    def test_date_limit(self):
        # 20 days window
        today = timezone.localtime()
        self.assertEqual(
            beginning_of_next_day(today - relativedelta(days=20)),
            test_date_limit_dates("", str(RecurrenceFrequency.DAILY.index), "20"),
        )
        # 1 month window
        self.assertEqual(
            beginning_of_next_day(today - relativedelta(months=1)),
            test_date_limit_dates("", str(RecurrenceFrequency.MONTHLY.index), "1"),
        )
        # billing cycle today, cutoff is the first of last month
        self.assertEqual(
            beginning_of_the_day((today - relativedelta(months=1)).replace(day=1)), test_date_limit_dates(today.day)
        )
        if today.day != monthrange(today.year, today.month)[1]:
            # if we are not the last day of the month
            # set billing day as tomorrow, so we are before it. in that case cutoff should be 1 of last month
            self.assertEqual(
                beginning_of_the_day((today - relativedelta(months=1)).replace(day=1)),
                test_date_limit_dates(today.day + 1),
            )
            # test with also a period cutoff of 1 day, which should take precedence
            self.assertEqual(
                beginning_of_the_day(today),
                test_date_limit_dates(today.day + 1, str(RecurrenceFrequency.DAILY.index), "1"),
            )
        if today.weekday() != monthrange(today.year, today.month)[0]:
            # if we are not the first day of the month
            # set billing day as yesterday, so we are after it. in that case cutoff should be 1 of this month
            self.assertEqual(beginning_of_the_day(today.replace(day=1)), test_date_limit_dates(today.day - 1))
            # test with also a period cutoff of 1 day, which should take precedence
            self.assertEqual(
                beginning_of_the_day(today),
                test_date_limit_dates(today.day - 1, str(RecurrenceFrequency.DAILY.index), "1"),
            )


def test_date_limit_dates(billing_days, freq="", interval="") -> datetime:
    AdjustmentRequestsCustomization.set("adjustment_requests_time_limit_monthly_cycle_day", billing_days)
    AdjustmentRequestsCustomization.set("adjustment_requests_time_limit_frequency", freq)
    AdjustmentRequestsCustomization.set("adjustment_requests_time_limit_interval", interval)
    return AdjustmentRequestsCustomization.get_date_limit()
