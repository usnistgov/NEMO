import datetime
from collections.abc import Mapping, Sequence
from datetime import timedelta
from importlib.metadata import PackageNotFoundError, version
from urllib.parse import quote

from django import template
from django.contrib.contenttypes.models import ContentType
from django.shortcuts import resolve_url
from django.template import Context, Template
from django.template.defaultfilters import date, time
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.formats import localize_input
from django.utils.html import escape, escapejs, format_html
from django.utils.safestring import mark_safe

from NEMO.constants import NEXT_PARAMETER_NAME
from NEMO.mixins import BillableItemMixin
from NEMO.models import Tool, User
from NEMO.utilities import get_full_url
from NEMO.views.customization import CustomizationBase, ProjectsAccountsCustomization

register = template.Library()


@register.filter
def dynamic_form_prepare_answers(saved_data):
    from NEMO.widgets.dynamic_form import prepare_questions_and_answers_for_saved_data

    return prepare_questions_and_answers_for_saved_data(saved_data)


@register.filter
def dynamic_form_format_answer_value(question_answer):
    """Formats the dynamic form answer value"""
    if not isinstance(question_answer, Mapping):
        return ""

    if "answer" in question_answer and isinstance(question_answer.get("question"), Mapping):
        question = question_answer["question"]
        user_input = question_answer["answer"]
    else:
        question = question_answer
        user_input = question_answer.get("user_input")

    if user_input is None or user_input == "":
        return ""

    suffix_value = question.get("suffix")
    suffix = f" {suffix_value}" if suffix_value not in (None, "") else ""
    if isinstance(user_input, Mapping):
        user_input = list(user_input.values())
    if isinstance(user_input, Sequence) and not isinstance(user_input, (str, bytes, bytearray)):
        return ", ".join(f"{value}{suffix}" for value in user_input if value is not None and value != "")
    return f"{user_input}{suffix}"


def dynamic_form_get_calendar_answers_for_saved_data(saved_data) -> dict:
    """Returns a dictionary of answers for questions with `calendar: true` for the given saved data."""
    from NEMO.widgets.dynamic_form import prepare_questions_and_answers_for_saved_data

    if not isinstance(saved_data, Mapping):
        return {}

    calendar_questions = {
        name: question
        for name, question in saved_data.items()
        if isinstance(question, Mapping) and question.get("type") != "group" and question.get("calendar") is True
    }

    answers_by_question = {}
    for question_answer in prepare_questions_and_answers_for_saved_data(calendar_questions):
        question_name = question_answer["name"]
        formatted_value = dynamic_form_format_answer_value(question_answer)
        label = question_answer["question"].get("title") or question_name
        answers_by_question[question_name] = f"{label}: {formatted_value}" if formatted_value else ""

    return answers_by_question


@register.filter
def calendar_question_answers(saved_data, post_run_data=None):
    """Render opted-in answers from saved data, with matching post-run names taking precedence."""
    answers = dynamic_form_get_calendar_answers_for_saved_data(saved_data)
    if post_run_data is not None:
        answers.update(dynamic_form_get_calendar_answers_for_saved_data(post_run_data))

    return "\n".join(answer for answer in answers.values() if answer)


@register.filter
def class_name(value):
    return value.__class__.__name__


@register.filter
def is_soon(time_to_check):
    """'Soon' is defined as within 10 minutes from now."""
    return time_to_check <= timezone.now() + timedelta(minutes=10)


@register.filter
def to_int(value):
    return int(value)


@register.filter
def wall_clock_ms(value: datetime.datetime) -> int:
    """
    Returns the facility's wall-clock time of a datetime as milliseconds since epoch, as if it was UTC.
    This is the same as JavaScript's Date.UTC(year, month, day, hours, minutes) for the facility's date & time,
    so it can be compared with dates/times picked in the browser, regardless of the browser's own timezone.
    """
    if timezone.is_aware(value):
        value = timezone.localtime(value)
    return int(value.replace(tzinfo=datetime.timezone.utc).timestamp() * 1000)


@register.filter
def to_date(value, arg=None):
    if value in (None, ""):
        return ""
    if isinstance(value, datetime.date):
        return date(value, arg)
    if isinstance(value, datetime.time):
        return time(value, arg)
    return value


# Function to format input date using python strftime and the date/time input formats from settings
@register.filter
def input_date_format(value, arg=None):
    if value in (None, ""):
        return ""
    return localize_input(value, arg)


@register.filter
def json_search_base(items_to_search, display="__str__"):
    result = "["
    for item in items_to_search:
        attr = getattr(item, display, None)
        display_value = attr() if callable(attr) else attr
        result += '{{"name":"{0}", "id":"{1}"}},'.format(escape(display_value), item.id)
    result = result.rstrip(",") + "]"
    return mark_safe(result)


@register.simple_tag
def json_search_base_with_extra_fields(items_to_search, *extra_fields, display="__str__"):
    """
    This tag is similar to the json_search_base filter, but adds extra information upon request.
    The type of object is always provided in the JSON output. Thus, you have a heterogeneous collection
    of objects and differentiate them in your JavaScript. The extra fields are only added when an
    object actually has that attribute. Otherwise, the code skips over the request.
    """
    result = "["
    for item in items_to_search:
        object_type = item.__class__.__name__.lower()
        attr = getattr(item, display, None)
        item_display = attr() if callable(attr) else attr
        # we need to escape the name and the extra fields in case they contain new lines etc. otherwise it breaks.
        result += '{{"name":"{0}", "id":"{1}", "type":"{2}"'.format(escapejs(item_display), item.id, object_type)
        # remove name just in case it's also given as extra fields (it would clash with search result name)
        for x in [field for field in extra_fields if field != "name"]:
            if hasattr(item, x):
                result += ', "{0}":"{1}"'.format(x, escapejs(getattr(item, x)))
        result += "},"
    result = result.rstrip(",") + "]"
    return mark_safe(result)


@register.simple_tag
def navigation_url(url_name, description, *conditions):
    if not conditions or any(conditions):
        try:
            return format_html('<li><a href="{}">{}</a></li>', reverse(url_name), description)
        except NoReverseMatch:
            pass
    return ""


@register.filter
def get_item(dict_or_array, key):
    if isinstance(dict_or_array, Mapping):
        return dict_or_array.get(key)
    elif isinstance(dict_or_array, Sequence):
        try:
            return dict_or_array[key]
        except IndexError:
            pass
    return None


@register.simple_tag
def project_selection_display(project):
    return render_template_string(ProjectsAccountsCustomization.get("project_selection_template"), "project", project)


@register.simple_tag
def render_template_string(template_string, obj_name, obj):
    contents = str(obj) if obj and not isinstance(obj, bool) else ""
    try:
        contents = Template(template_string).render(Context({obj_name: obj}))
    except:
        pass
    return mark_safe(contents)


dist_version: str = "0"


@register.simple_tag
def app_version() -> str:
    global dist_version
    if dist_version != "0":
        return dist_version
    else:
        try:
            dist_version = version("NEMO")
        except PackageNotFoundError:
            # package is not installed
            dist_version = None
            pass
    return dist_version


@register.filter
def concat(value, arg):
    return str(value) + str(arg)


# deprecated, use `customizations|get_item:'item_key'`
@register.filter
def customization(customization_key, key):
    return CustomizationBase.get_instance(customization_key).get(key)


@register.filter
def app_installed(app_name):
    from django.apps import apps

    return apps.is_installed(app_name)


@register.filter
def content_type(obj):
    if obj:
        return ContentType.objects.get_for_model(obj)


@register.simple_tag(takes_context=True)
def admin_edit_url(context, obj, redirect_url=None):
    user = context["request"].user
    try:
        obj_type = content_type(obj)
        permission = user.has_perm(f"{obj_type.app_label}.change_{obj_type.model}", obj)
        if permission:
            url = reverse(f"admin:{obj_type.app_label}_{obj_type.model}_change", args=[obj.id])
            if redirect_url:
                url += f"?{NEXT_PARAMETER_NAME}={quote(redirect_url)}"
            return url
    except:
        pass


@register.simple_tag(takes_context=True)
def admin_add_url(context, app_label, model_name, next_url=None):
    user = context["request"].user
    try:
        permission = user.has_perm(f"{app_label}.add_{model_name}")
        if permission:
            url = reverse(f"admin:{app_label}_{model_name}_add")
            if next_url:
                url += f"?{NEXT_PARAMETER_NAME}={quote(next_url)}"
            return url
    except:
        pass


@register.filter
def billable_display(item: BillableItemMixin, user: User):
    return item.get_display(user) if item else ""


@register.filter(name="last_index")
def last_index(value, arg):
    return value.rfind(arg)


@register.filter(name="index")
def index_filter(value, arg):
    return value.find(arg)


@register.inclusion_tag("snippets/button.html")
def button(
    value, type="default", size="", icon=None, onclick=None, dismiss="", submit=None, title=None, url="", **kwargs
):
    """
    This tag is useful to provide a consistent button experience throughout the application.
    Button types are "view", "save", "add", "edit", "delete", "export", "warn", "default".
    Button sizes are "xsmall", "small", "medium", "large".
    """
    # Assume save button is a submit button
    submit = submit if submit is not None else type == "save"
    btn_class = "btn "
    btn_icon = f"glyphicon "
    second_icon = ""
    if size == "xsmall":
        btn_class += "btn-xs "
    elif size == "small":
        btn_class += "btn-sm "
    elif size == "large":
        btn_class += "btn-large "
    if type in ["save", "add"]:
        btn_class += "btn-success"
        second_icon = "glyphicon-plus-sign" if type == "add" else "glyphicon-floppy-save"
    elif type in ["edit", "info"]:
        btn_class += "btn-info"
        second_icon = "glyphicon-edit"
    elif type == "warn":
        btn_class += "btn-warning"
    elif type == "export":
        btn_class += "btn-primary"
        second_icon = "glyphicon-export"
    elif type == "view":
        btn_class += "btn-primary"
        second_icon = "glyphicon-search"
    elif type == "delete":
        btn_class += "btn-danger"
        second_icon = "glyphicon-trash"
    elif type == "default":
        btn_class += "btn-default"
    return {
        "btn_element": "a" if url else "button",
        "btn_value": value,
        "btn_title": value if title is None else title,
        "btn_class": btn_class,
        "btn_icon": btn_icon + second_icon if icon is None else btn_icon + icon,
        "btn_onclick": onclick if onclick is not None else "submit_and_disable(this);" if submit else "",
        "btn_type": None if url else "submit" if submit else "button",
        "btn_url": resolve_url(url) if url else None,
        "btn_dismiss": dismiss,
        "kwargs": {
            key.replace("_", "-"): value for key, value in kwargs.items()
        },  # pass the rest of the kwargs directly to the button to be used as attributes
    }


@register.simple_tag(takes_context=True)
def absolute_url(context, view_name, *args, **kwargs):
    url = reverse(view_name, args=args, kwargs=kwargs)
    return get_full_url(url, request=context["request"])


@register.filter(name="can_be_adjusted")
def can_be_adjusted(value, arg) -> bool:
    if not issubclass(type(value), BillableItemMixin):
        return False
    else:
        return value.can_be_adjusted(arg)


@register.filter(name="is_staff_on_tool")
def is_staff_on_tool(user: User, tool: Tool) -> bool:
    if not user:
        return False
    elif user.is_staff:
        # Regular staff is staff regardless of tool
        return True
    else:
        if not tool or not isinstance(tool, Tool):
            return False
        else:
            return user in tool.staff.all()


@register.simple_tag
def render_tool_properties(tool_properties):
    """
    Recursively renders a tool's properties, including nested dictionaries.
    The key format for nested values will be `parent key - child key`.
    Schema-defined properties are displayed first, custom ones after.
    """
    from NEMO.utilities import load_properties_schemas

    schema_keys = list(load_properties_schemas("Tool").get("properties", {}).keys())
    ordered_properties = {k: tool_properties[k] for k in schema_keys if k in tool_properties}
    ordered_properties.update({k: v for k, v in tool_properties.items() if k not in schema_keys})

    html_output = ""

    def render_nested_properties(props, parent_key):
        nonlocal html_output
        for key, value in props.items():
            # Format the key with `parent key - child key`
            property_key = f"{parent_key.capitalize()} - {key.capitalize()}" if parent_key else key.capitalize()

            if isinstance(value, dict):  # Handle nested dictionaries
                render_nested_properties(value, property_key)
            else:  # Handle simple key-value properties
                if value:  # Only render non-empty values
                    if isinstance(value, list):
                        value = ", ".join([str(val) for val in value])
                    html_output += f"""
                    <div class="tool-property">
                        <strong>{property_key}:</strong> {value}
                    </div>
                    """

    render_nested_properties(ordered_properties, "")
    return mark_safe(html_output)
