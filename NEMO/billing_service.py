import json
from hashlib import sha256
from logging import getLogger
from typing import List, Set

from django.conf import settings
from django.core.cache import cache
from django.db.models import Q
from requests import get

from NEMO.models import Project, User

logger = getLogger(__name__)


class BillingService:
    @property
    def config(self):
        return getattr(settings, "BILLING_SERVICE", {})

    def is_available(self):
        return self.config.get("available", False)

    def get_project_leads_cache_timeout(self):
        try:
            return max(0, int(self.config.get("project_leads_cache_timeout", 3600)))  # Default to 1 hour
        except (TypeError, ValueError):
            logger.warning("invalid billing service project_leads_cache_timeout; caching disabled")
            return 0

    def _project_leads_cache_key(self, project_lead_url, keyword_arguments, cache_timeout=None):
        if cache_timeout is None:
            cache_timeout = self.get_project_leads_cache_timeout()
        if cache_timeout <= 0:
            return None
        try:
            cache_key_data = json.dumps(
                {
                    "url": project_lead_url,
                    "params": {"$format": "json"},
                    "kwargs": keyword_arguments,
                    "timeout": cache_timeout,
                },
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        except (TypeError, ValueError):
            return None
        return f"nemo:project_leads:{sha256(cache_key_data.encode('utf-8')).hexdigest()}"

    @staticmethod
    def _valid_project_leads(project_leads):
        required_fields = {"username", "first_name", "last_name", "application_name"}
        return isinstance(project_leads, list) and all(
            isinstance(project_lead, dict) and required_fields.issubset(project_lead) for project_lead in project_leads
        )

    def _get_project_leads(self, project_lead_url, keyword_arguments):
        latest_pis_params = {"$format": "json"}
        cache_timeout = self.get_project_leads_cache_timeout()
        cache_key = self._project_leads_cache_key(project_lead_url, keyword_arguments, cache_timeout)
        if cache_key:
            try:
                cached_project_leads = cache.get(cache_key)
                if self._valid_project_leads(cached_project_leads):
                    return cached_project_leads
                if cached_project_leads is not None:
                    cache.delete(cache_key)
            except Exception:
                logger.warning("error reading project leads from cache", exc_info=True)

        latest_pis_response = get(project_lead_url, params=latest_pis_params, **keyword_arguments)
        raise_for_status = getattr(latest_pis_response, "raise_for_status", None)
        if callable(raise_for_status):
            raise_for_status()
        status_code = getattr(latest_pis_response, "status_code", None)
        if status_code is not None and not 200 <= status_code < 300:
            raise ValueError(f"project leads request failed with status {status_code}")
        latest_pis_data = latest_pis_response.json()["d"]
        if not self._valid_project_leads(latest_pis_data):
            raise ValueError("invalid project leads response")
        if cache_key:
            try:
                cache.set(cache_key, latest_pis_data, timeout=cache_timeout)
            except Exception:
                logger.warning("error writing project leads to cache", exc_info=True)
        return latest_pis_data

    @staticmethod
    def is_user_pi(user: User, latest_pis_data, activity, user_managed_applications: List[str]):
        # Check if the user is set as a PI in NEMO, otherwise check from latest_pis_data
        application = activity["application_name"]
        if application in user_managed_applications:
            return True
        else:
            application_pi_row = next((x for x in latest_pis_data if x["application_name"] == application), None)
            return application_pi_row is not None and (
                user.username == application_pi_row["username"]
                or (
                    user.first_name == application_pi_row["first_name"]
                    and user.last_name == application_pi_row["last_name"]
                )
            )

    def billing_dict(
        self, start_date, end_date, user, formatted_applications, project_id=None, account_id=None, force_pi=False
    ):
        # The parameter force_pi allows us to display information as if the user was the project pi
        # This is useful on the admin project billing page to display other project users for example
        dictionary = {}

        if not self.is_available():
            return dictionary

        cost_activity_url = self.config["cost_activity_url"]
        project_lead_url = self.config["project_lead_url"]
        keyword_arguments = self.config["keyword_arguments"]

        cost_activity_params = {
            "created_date_gte": f"'{start_date.strftime('%m/%d/%Y')}'",
            "created_date_lt": f"'{end_date.strftime('%m/%d/%Y')}'",
            "application_names": f"'{formatted_applications}'",
            "$format": "json",
        }
        cost_activity_response = get(cost_activity_url, params=cost_activity_params, **keyword_arguments)
        cost_activity_data = cost_activity_response.json()["d"]

        if not force_pi:
            latest_pis_data = self._get_project_leads(project_lead_url, keyword_arguments)

        project_totals = {}
        application_totals = {}
        account_totals = {}
        user_pi_applications = list()
        # Construct a tree of account, application, project, and member total spending
        cost_activities_tree = {}
        user_managed_applications = (
            [
                project.application_identifier
                for project in Project.objects.filter(
                    Q(id__in=user.managed_projects.values_list("id", flat=True))
                    | Q(account_id__in=user.managed_accounts.values_list("id", flat=True))
                )
            ]
            if not force_pi
            else []
        )
        for activity in cost_activity_data:
            if (project_id and activity["project_id"] != str(project_id)) or (
                account_id and activity["account_id"] != str(account_id)
            ):
                continue
            project_totals.setdefault(activity["project_id"], 0)
            application_totals.setdefault(activity["application_id"], 0)
            account_totals.setdefault(activity["account_id"], 0)
            account_key = (activity["account_id"], activity["account_name"])
            application_key = (activity["application_id"], activity["application_name"])
            project_key = (activity["project_id"], activity["project_name"])
            user_key = (activity["member_id"], User.objects.filter(id__in=[activity["member_id"]]).first())
            user_is_pi = (
                self.is_user_pi(user, latest_pis_data, activity, user_managed_applications) if not force_pi else True
            )
            if user_is_pi:
                user_pi_applications.append(activity["application_id"])
            if user_is_pi or str(user.id) == activity["member_id"]:
                cost_activities_tree.setdefault((activity["account_id"], activity["account_name"]), {})
                cost_activities_tree[account_key].setdefault(application_key, {})
                cost_activities_tree[account_key][application_key].setdefault(project_key, {})
                cost_activities_tree[account_key][application_key][project_key].setdefault(user_key, 0)
                cost = 0
                if activity["cost"] is not None:
                    cost = -activity["cost"] if activity["activity_type"] == "refund_activity" else activity["cost"]
                cost_activities_tree[account_key][application_key][project_key][user_key] = (
                    cost_activities_tree[account_key][application_key][project_key][user_key] + cost
                )
                project_totals[activity["project_id"]] = project_totals[activity["project_id"]] + cost
                application_totals[activity["application_id"]] = application_totals[activity["application_id"]] + cost
                account_totals[activity["account_id"]] = account_totals[activity["account_id"]] + cost
        dictionary["spending"] = (
            {
                "activities": cost_activities_tree,
                "project_totals": project_totals,
                "application_totals": application_totals,
                "account_totals": account_totals,
                "user_pi_applications": user_pi_applications,
            }
            if cost_activities_tree
            else {"activities": {}}
        )
        return dictionary

    def get_managed_projects(self, user: User) -> Set[Project]:
        # This function will get managed projects from NEMO and also attempt to get them from the billing service
        # We need to use the actual projects and accounts so we can prefetch them beforehand to speed up the process
        managed_projects = set(user.managed_projects.all())
        managed_accounts = set(user.managed_accounts.all())
        managed_projects = managed_projects.union(
            {project for account in managed_accounts for project in account.project_set.all()}
        )
        if self.is_available():
            # if we have a billing service, use it to determine project lead
            try:
                project_lead_url = self.config["project_lead_url"]
                keyword_arguments = self.config["keyword_arguments"]
                latest_pis_data = self._get_project_leads(project_lead_url, keyword_arguments)
                for project_lead in latest_pis_data:
                    if project_lead["username"] == user.username or (
                        project_lead["first_name"] == user.first_name and project_lead["last_name"] == user.last_name
                    ):
                        for managed_project in Project.objects.filter(
                            application_identifier=project_lead["application_name"]
                        ):
                            managed_projects.add(managed_project)
            except Exception:
                logger.exception("error loading project leads from billing service")
        return managed_projects


billing_service = BillingService()
