import importlib.metadata
from logging import getLogger
from typing import Callable, Sequence

from django.apps import AppConfig, apps
from django.conf import settings
from django.core.checks import Error, register
from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured
from django.db.models import Field, ForeignObjectRel
from django.http import HttpResponse
from django.shortcuts import render
from packaging.requirements import Requirement
from packaging.version import InvalidVersion, Version

from NEMO.constants import EXTRA_POLICIES_SETTING

utils_logger = getLogger(__name__)


N001 = "plugins.N001"


class NEMOPluginConfig(AppConfig):

    @classmethod
    def get_plugin_id(cls):
        # Used to make EmailCategory and other IntegerChoices ranges unique
        return getattr(settings, f"{cls.name.upper()}_PLUGIN_ID", getattr(cls, "plugin_id"))


@register()
def check_unique_plugin_ids(app_configs, silent=False, **kwargs):
    errors = []
    if getattr(settings, "PLUGIN_ID_DUPLICATE_CHECK", True):

        plugin_ids = {}

        for config in apps.get_app_configs():
            if isinstance(config, NEMOPluginConfig):
                plugin_id = config.get_plugin_id()

                if plugin_id is None:
                    continue

                plugin_id = str(plugin_id)

                # Check for conflicting plugin_ids
                if plugin_id in plugin_ids:
                    conflicting_app_name = plugin_ids[plugin_id]
                    errors.append(
                        Error(
                            f"App '{config.name}' (class: {config.__class__.__name__}) has a conflicting 'plugin_id': '{plugin_id}'.",
                            hint=f"This ID is already used by app '{conflicting_app_name}'. Change the 'plugin_id' to be unique.",
                            id=N001,
                        )
                    )
                else:
                    plugin_ids[plugin_id] = config.name
    return errors


# Useful function to render and combine 2 separate django templates
def render_combine_responses(request, original_response: HttpResponse, template_name, context):
    """Combines contents of an original http response with a new one"""
    additional_content = render(request, template_name, context)
    original_response.content += additional_content.content
    return original_response


def check_extra_dependencies(app_name, extra_names: list[str]):
    """
    Checks if the extra dependencies for a given app are satisfied. If not, it either
    raises an error or logs a warning depending on the application settings.

    Parameters:
        app_name (str): Name of the application for which dependencies are validated.
        extra_names (List[str]): List of extra dependency group names to be checked.

    Raises:
        ImproperlyConfigured: If the required dependencies are not satisfied and the
            dependency check setting is enabled.

    """
    requirements = get_extra_requires(app_name, extra_names)
    if not is_any_requirement_satisfied(requirements):
        message = f"{app_name} requires one of following dependencies: {' or '.join(str(requirement) for requirement in requirements)}"
        if not settings.DEBUG and getattr(settings, "PLUGIN_DEPENDENCY_CHECK", True):
            raise ImproperlyConfigured(message)
        else:
            utils_logger.warning(message)


# Checks that at least one requirement in the list is satisfied and returns the first one
def is_any_requirement_satisfied(requirements: list[Requirement], prereleases=False) -> Requirement | None:
    for requirement in requirements:
        try:
            if isinstance(requirement, str):
                requirement = Requirement(requirement)
            dist_version = importlib.metadata.version(requirement.name)
            if check_version_satisfies(dist_version, requirement, prereleases):
                return requirement
        except (importlib.metadata.PackageNotFoundError, InvalidVersion):
            continue
    return None


def check_version_satisfies(installed_version, requirement, prereleases=False) -> bool:
    """Check if the installed version satisfies the requirement."""
    installed_version = Version(installed_version)
    for specifier in requirement.specifier:
        if not specifier.contains(installed_version, prereleases=prereleases):
            return False
    return True


def get_extra_requires(app_name, extra_names: list[str]) -> list[Requirement]:
    requirements: list[Requirement] = []
    distribution = importlib.metadata.distribution(app_name)
    requires = distribution.requires or []
    for req in requires:
        requirement = Requirement(req)
        for extra_name in extra_names:
            if requirement.marker and requirement.marker.evaluate({"extra": extra_name}):
                requirements.append(requirement)
    return requirements


# Use this function in apps config ready function to add new types of notifications
def add_dynamic_notification_types(notification_types: list[tuple[str, str]]):
    from NEMO.models import Notification, LandingPageChoice

    add_dynamic_choices_to_choice_field(Notification._meta.get_field("notification_type"), notification_types)
    add_dynamic_choices_to_choice_field(LandingPageChoice._meta.get_field("notifications"), notification_types)


# Use this function in apps config ready function to add new types of email categories
def add_dynamic_email_categories(email_categories: list[tuple[int, str]]):
    from NEMO.models import EmailLog

    add_dynamic_choices_to_choice_field(EmailLog._meta.get_field("category"), email_categories)


def add_dynamic_choices_to_choice_field(
    field: Field | ForeignObjectRel, new_choices: list[tuple[str, str]] | list[tuple[int, str]]
):
    try:
        original_choices = list(field.choices)

        for new_choice in new_choices:
            if new_choice not in original_choices:
                original_choices.append(new_choice)
        field.choices = original_choices
    except FieldDoesNotExist:
        utils_logger.exception("Error adding dynamic choices: {}".format(new_choices))


def add_extra_policy_class(policy_class_name: str):
    from NEMO import policy

    current_policies = list(getattr(settings, EXTRA_POLICIES_SETTING, []))

    # Append only if not already present (prevents duplicates on reload)
    if policy_class_name not in current_policies:
        current_policies.append(policy_class_name)
        setattr(settings, EXTRA_POLICIES_SETTING, current_policies)

    # Replace private attribute to avoid stale references
    policy.policy_class._policies = policy.get_policy_classes()


def extend_admin_class(
    model_class,
    mixins: Sequence[type] = (),
    attrs: dict | Callable[[type], dict] | None = None,
) -> type | None:
    """
    Re-registers the admin of model_class with a subclass of its currently registered admin class.
    This keeps customizations made by NEMO or other plugins, and lets several plugins extend the same admin.

    :param model_class: the model class to replace the admin for
    :param mixins: added first in the class hierarchy, so their methods take precedence over the current admin's.
    Mixins the current admin class already has are skipped.
    :param attrs: class attributes to set. Can be a callable taking the current admin class and returning the
    attributes, to build on top of the current values (actions, inlines, list_display etc.)
    :return: the admin class registered for model_class after the call, or None if the admin isn't installed or
    the model is not registered

    Note: like NEMO's add_inline_to_admin_class, this creates a new ModelAdmin instance, so changes made directly
    on the previous instance are lost.
    """
    from django.apps import apps

    if not apps.is_installed("django.contrib.admin"):
        return None

    from django.contrib import admin

    model_admin = admin.site._registry.get(model_class)
    if not model_admin:
        utils_logger.warning(
            f"Could not extend the admin of {model_class._meta.label}: the model is not registered in the admin"
        )
        return None

    original_admin_class = model_admin.__class__
    new_attrs = (attrs(original_admin_class) if callable(attrs) else attrs) or {}
    new_mixins = tuple(mixin for mixin in mixins if not issubclass(original_admin_class, mixin))
    missing = object()
    if not new_mixins and all(getattr(original_admin_class, k, missing) == v for k, v in new_attrs.items()):
        # nothing to change
        return original_admin_class

    new_admin_class = type(original_admin_class.__name__, (*new_mixins, original_admin_class), new_attrs)
    admin.site.unregister(model_class)
    admin.site.register(model_class, new_admin_class)
    return new_admin_class


def add_inline_to_admin_class(model_class, inline_class):
    def add_inline(admin_class) -> dict:
        inlines = list(admin_class.inlines)
        return {"inlines": inlines if inline_class in inlines else [inline_class, *inlines]}

    extend_admin_class(model_class, attrs=add_inline)
