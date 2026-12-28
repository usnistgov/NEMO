import datetime
import json
from collections import Counter

from django import forms
from django.contrib import admin, messages
from django.contrib.admin import register
from django.contrib.admin.decorators import display
from django.contrib.admin.models import LogEntry
from django.contrib.admin.widgets import FilteredSelectMultiple
from django.contrib.auth.admin import GroupAdmin
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.admin import GenericStackedInline
from django.db.models import Exists, OuterRef, Q
from django.db.models.fields.files import FieldFile
from django.forms import BaseInlineFormSet, ModelMultipleChoiceField
from django.template.defaultfilters import linebreaksbr, urlencode
from django.utils.safestring import mark_safe
from django.utils.text import capfirst
from mptt.admin import DraggableMPTTAdmin, MPTTAdminForm, TreeRelatedFieldListFilter

from NEMO.actions import (
    access_requests_export_csv,
    adjustment_requests_export_csv,
    adjustment_requests_mark_as_applied,
    create_next_interlock,
    csv_interlock_status_report,
    disable_selected_cards,
    duplicate_configuration,
    duplicate_tool_configuration,
    duplicate_tool_usage_questions,
    enable_selected_cards,
    lock_selected_interlocks,
    rebuild_area_tree,
    synchronize_with_tool_usage,
    unlock_selected_interlocks,
    waive_selected_charges,
)
from NEMO.constants import (
    CALENDAR_AREA_ACCESS_DEFAULT_COLOR,
    CALENDAR_AREA_RESERVATION_DEFAULT_COLOR,
    CALENDAR_PROJECT_DEFAULT_COLOR,
    CALENDAR_TOOL_RESERVATION_DEFAULT_COLOR,
    CALENDAR_TOOL_USAGE_DEFAULT_COLOR,
)
from NEMO.fields import set_reverse_many_to_many_admin_field
from NEMO.forms import BuddyRequestForm, RecurringConsumableChargeForm, UserPreferencesForm
from NEMO.mixins import ModelAdminRedirectMixin, ObjPermissionAdminMixin
from NEMO.models import (
    Account,
    AccountType,
    ActivityHistory,
    AdjustmentRequest,
    Alert,
    AlertCategory,
    Area,
    AreaAccessRecord,
    BadgeReader,
    BuddyRequest,
    Chemical,
    ChemicalHazard,
    Closure,
    ClosureTime,
    Comment,
    Configuration,
    ConfigurationHistory,
    ConfigurationOption,
    Consumable,
    ConsumableCategory,
    ConsumableWithdraw,
    ContactInformation,
    ContactInformationCategory,
    CoreFacility,
    Customization,
    Door,
    EmailLog,
    Interlock,
    InterlockCard,
    InterlockCardCategory,
    LandingPageChoice,
    MembershipHistory,
    News,
    Notification,
    OnboardingPhase,
    PhysicalAccessLevel,
    PhysicalAccessLog,
    Project,
    ProjectDiscipline,
    ProjectDocuments,
    ProjectType,
    RecurringConsumableCharge,
    RequestMessage,
    Reservation,
    ReservationQuestions,
    Resource,
    ResourceCategory,
    SafetyCategory,
    SafetyIssue,
    SafetyItem,
    SafetyItemDocuments,
    SafetyTraining,
    ScheduledOutage,
    ScheduledOutageCategory,
    StaffAbsence,
    StaffAbsenceType,
    StaffAssistanceRequest,
    StaffAvailability,
    StaffAvailabilityCategory,
    StaffCharge,
    StaffKnowledgeBaseCategory,
    StaffKnowledgeBaseItem,
    StaffKnowledgeBaseItemDocuments,
    Task,
    TaskCategory,
    TaskHistory,
    TaskImages,
    TaskStatus,
    TemporaryPhysicalAccess,
    TemporaryPhysicalAccessRequest,
    Tool,
    ToolCredentials,
    ToolDocuments,
    ToolQualificationGroup,
    ToolUsageCounter,
    ToolUsageQuestions,
    ToolWaitList,
    TrainingSession,
    UnplannedOutage,
    UsageEvent,
    User,
    UserDocuments,
    UserKnowledgeBaseCategory,
    UserKnowledgeBaseItem,
    UserKnowledgeBaseItemDocuments,
    UserOnboardingPhase,
    UserPreferences,
    UserSafetyTraining,
    UserType,
    record_active_state,
    record_local_many_to_many_changes,
    record_remote_many_to_many_changes_and_save,
)
from NEMO.utilities import admin_get_item, format_daterange
from NEMO.views.customization import ApplicationCustomization, CoreFacilityCustomization, ProjectsAccountsCustomization
from NEMO.widgets.dynamic_form import DynamicForm, PostUsageGroupQuestion, admin_render_dynamic_form_preview


def has_fk_filter(fk_field_name: str, title: str):
    filter_title = title
    param = f"has_{fk_field_name}"

    class HasForeignKeyFilter(admin.SimpleListFilter):
        title = filter_title
        parameter_name = param

        def lookups(self, request, model_admin):
            return (
                ("yes", f"Has {title}"),
                ("no", f"No {title}"),
            )

        def queryset(self, request, queryset):
            value = self.value()
            if value == "yes":
                return queryset.filter(**{f"{fk_field_name}__isnull": False})
            if value == "no":
                return queryset.filter(**{f"{fk_field_name}__isnull": True})
            return queryset

    HasForeignKeyFilter.__name__ = f"Has{title.replace(' ', '')}Filter"
    return HasForeignKeyFilter


# Formset to require at least one inline form
class AtLeastOneRequiredInlineFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        if not any(cleaned_data and not cleaned_data.get("DELETE", False) for cleaned_data in self.cleaned_data):
            raise forms.ValidationError("A minimum of one item is required.")


class DocumentModelAdmin(admin.TabularInline):
    extra = 1


class SeparatedStackedInline(admin.StackedInline):
    """Stacked inline with each item displayed as its own section, with a header bar and a border"""

    class Media:
        css = {"all": ("admin/stacked_inline/stacked_inline.css",)}


class CoreFacilityAdminForm(forms.ModelForm):
    class Meta:
        model = CoreFacility
        fields = "__all__"

    core_facility_tools = forms.ModelMultipleChoiceField(
        queryset=Tool.objects.all(),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="Core facility tools", is_stacked=False),
    )
    core_facility_areas = forms.ModelMultipleChoiceField(
        queryset=Area.objects.all(),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="Core facility areas", is_stacked=False),
    )
    core_facility_consumables = forms.ModelMultipleChoiceField(
        queryset=Consumable.objects.all(),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="Core facility consumable", is_stacked=False),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # We are filtering out already set tools, areas and consumables
        queryset_filter = Q(core_facility__isnull=True) | Q(core_facility_id=self.instance.pk)
        if "external_id" in self.fields:
            self.fields["external_id"].label = CoreFacilityCustomization.get("core_facility_external_id_name")

        # Exclude children tools since their core facility is their parent's
        if "core_facility_tools" in self.fields:
            self.fields["core_facility_tools"].queryset = Tool.objects.filter(
                Q(_core_facility_id=self.instance.pk) | Q(_core_facility__isnull=True)
            ).exclude(parent_tool__isnull=False)
            set_reverse_many_to_many_admin_field(self, "core_facility_tools", "tools")
        if "core_facility_areas" in self.fields:
            self.fields["core_facility_areas"].queryset = Area.objects.filter(queryset_filter)
            set_reverse_many_to_many_admin_field(self, "core_facility_areas", "areas")
        if "core_facility_consumables" in self.fields:
            self.fields["core_facility_consumables"].queryset = Consumable.objects.filter(queryset_filter)
            set_reverse_many_to_many_admin_field(self, "core_facility_consumables", "consumables")


@register(CoreFacility)
class CoreFacilityAdmin(admin.ModelAdmin):
    list_display = ["name", "get_external_id"]
    form = CoreFacilityAdminForm

    def save_model(self, request, obj: CoreFacility, form, change):
        super().save_model(request, obj, form, change)
        if "core_facility_tools" in form.changed_data:
            obj.tools.set(form.cleaned_data["core_facility_tools"])
        if "core_facility_areas" in form.changed_data:
            obj.areas.set(form.cleaned_data["core_facility_areas"])
        if "core_facility_consumables" in form.changed_data:
            obj.consumables.set(form.cleaned_data["core_facility_consumables"])

    @admin.display(ordering="external_id")
    def get_external_id(self, core_facility: CoreFacility):
        return core_facility.external_id


class ToolAdminForm(forms.ModelForm):
    class Meta:
        model = Tool
        fields = "__all__"

    class Media:
        js = ["admin/tool/tool.js"]

    qualified_users = forms.ModelMultipleChoiceField(
        queryset=User.objects.all(),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="Users", is_stacked=False),
    )

    required_resources = forms.ModelMultipleChoiceField(
        queryset=Resource.objects.all(),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="Required resources", is_stacked=False),
    )

    nonrequired_resources = forms.ModelMultipleChoiceField(
        queryset=Resource.objects.all(),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="Nonrequired resources", is_stacked=False),
    )

    _tool_calendar_color = forms.CharField(
        label="Tool usage calendar color",
        required=False,
        max_length=9,
        initial=CALENDAR_TOOL_USAGE_DEFAULT_COLOR,
        widget=forms.TextInput(attrs={"type": "color"}),
    )
    _tool_reservation_calendar_color = forms.CharField(
        label="Tool reservation calendar color",
        required=False,
        max_length=9,
        initial=CALENDAR_TOOL_RESERVATION_DEFAULT_COLOR,
        widget=forms.TextInput(attrs={"type": "color"}),
    )

    def __init__(self, *args, **kwargs):
        super(ToolAdminForm, self).__init__(*args, **kwargs)
        # Limit interlock selection to ones not already linked (make sure to include current one)
        if "_interlock" in self.fields:
            self.fields["_interlock"].queryset = Interlock.objects.filter(
                Q(id=self.instance._interlock_id) | Q(tool__isnull=True, door__isnull=True)
            )
        set_reverse_many_to_many_admin_field(self, "qualified_users", "user_set")
        set_reverse_many_to_many_admin_field(self, "required_resources", "required_resource_set")
        set_reverse_many_to_many_admin_field(self, "nonrequired_resources", "nonrequired_resource_set")

    def clean(self):
        cleaned_data = super().clean()
        image = cleaned_data.get("_image")

        # only resize if an image is present and has changed
        if image and not isinstance(image, FieldFile):
            from NEMO.utilities import resize_image

            # resize image to 500x500 maximum
            cleaned_data["_image"] = resize_image(image, 500)

        return cleaned_data


class ToolDocumentsInline(DocumentModelAdmin):
    model = ToolDocuments


@register(Tool)
class ToolAdmin(admin.ModelAdmin):
    inlines = [ToolDocumentsInline]
    list_select_related = ("_core_facility",)
    list_display = (
        "name_display",
        "_category",
        "visible",
        "operational_display",
        "_operation_mode",
        "_core_facility",
        "problematic",
        "is_configurable",
        "id",
    )
    filter_horizontal = ("_backup_owners", "_staff", "_superusers", "_adjustment_request_reviewers")
    search_fields = ("name", "_description", "_serial")
    list_filter = (
        "visible",
        "_operational",
        "_operation_mode",
        "_category",
        "_location",
        ("_core_facility", admin.RelatedOnlyFieldListFilter),
        ("_requires_area_access", admin.RelatedOnlyFieldListFilter),
    )
    autocomplete_fields = [
        "_primary_owner",
        "parent_tool",
        "_grant_physical_access_level_upon_qualification",
    ]
    actions = [duplicate_tool_configuration]
    form = ToolAdminForm
    fieldsets = (
        (
            None,
            {
                "fields": (
                    "name",
                    "parent_tool",
                    "_category",
                    "_operation_mode",
                    "_core_facility",
                    "qualified_users",
                    "_problem_shutdown_enabled",
                )
            },
        ),
        (
            "Additional Information",
            {
                "fields": (
                    "_description",
                    "_serial",
                    "_image",
                    "_tool_calendar_color",
                    "_tool_reservation_calendar_color",
                    "_properties",
                )
            },
        ),
        (
            "Current state",
            {"fields": ("visible", "_operational", "_commissioned_date", "_decommissioned_date")},
        ),
        (
            "Contact information",
            {
                "fields": (
                    "_primary_owner",
                    "_backup_owners",
                    "_staff",
                    "_superusers",
                    "_notification_email_address",
                    "_location",
                    "_phone_number",
                )
            },
        ),
        (
            "Approval",
            {"fields": ("_adjustment_request_reviewers", "_facility_managers_can_review_adjustment_requests")},
        ),
        (
            "Reservation",
            {
                "fields": (
                    "_reservation_horizon",
                    "_missed_reservation_threshold",
                    "_late_cancellation_reservation_threshold",
                    "_abuse_weight",
                )
            },
        ),
        (
            "Usage policy",
            {
                "fields": (
                    "_policy_off_between_times",
                    "_policy_off_start_time",
                    "_policy_off_end_time",
                    "_policy_off_weekend",
                    "_minimum_usage_block_time",
                    "_maximum_usage_block_time",
                    "_maximum_reservations_per_day",
                    "_maximum_future_reservations",
                    "_minimum_time_between_reservations",
                    "_maximum_future_reservation_time",
                )
            },
        ),
        (
            "Qualification expiration",
            {
                "fields": (
                    "_qualification_reminder_days",
                    "_qualification_expiration_days",
                    "_qualification_expiration_never_used_days",
                    "_qualification_notification_email",
                )
            },
        ),
        (
            "Area Access",
            {
                "fields": (
                    "_requires_area_access",
                    "_requires_area_occupancy_minimum",
                    "_grant_physical_access_level_upon_qualification",
                    "_grant_badge_reader_access_upon_qualification",
                    "_interlock",
                    "_max_delayed_logoff",
                    "_ask_to_leave_area_when_done_using",
                )
            },
        ),
        ("Dependencies", {"fields": ("required_resources", "nonrequired_resources")}),
    )

    def save_model(self, request, obj, form, change):
        """
        Explicitly record any project membership changes on non-child tools.
        """
        if not obj.allow_wait_list() and obj.current_wait_list():
            obj.current_wait_list().update(deleted=True)
            messages.warning(
                request,
                f"The wait list for {obj} has been deleted because the current operation mode does not allow it.",
            )

        if obj.parent_tool:
            super(ToolAdmin, self).save_model(request, obj, form, change)
        else:
            record_remote_many_to_many_changes_and_save(
                request, obj, form, change, "qualified_users", super(ToolAdmin, self).save_model
            )
            if "required_resources" in form.changed_data:
                obj.required_resource_set.set(form.cleaned_data["required_resources"])
            if "nonrequired_resources" in form.changed_data:
                obj.nonrequired_resource_set.set(form.cleaned_data["nonrequired_resources"])


class ToolUsageQuestionsAdminForm(forms.ModelForm):
    class Meta:
        model = ToolUsageQuestions
        fields = "__all__"

    class Media:
        js = ("admin/dynamic_form_preview/dynamic_form_preview.js",)
        css = {"": ("admin/dynamic_form_preview/dynamic_form_preview.css",)}

    def clean_questions(self):
        questions = self.cleaned_data["questions"]
        try:
            return json.dumps(json.loads(questions), indent=4)
        except:
            pass
        return questions

    def clean(self):
        cleaned_data = super(ToolUsageQuestionsAdminForm, self).clean()
        only_tools = cleaned_data.get("only_for_tools") or Tool.objects.all()
        questions_type = cleaned_data.get("questions_type")
        questions = cleaned_data.get("questions")
        if questions_type and questions:
            fake_project = Project(id=0)
            fake_user = User(id=0)
            for tool in only_tools:
                usage_questions = list(
                    tool._get_usage_questions(questions_type, fake_user, fake_project).exclude(id=self.instance.id)
                ) + [ToolUsageQuestions(questions=questions)]
                names = []
                for usage_question in usage_questions:
                    for question in DynamicForm(usage_question.questions).questions:
                        names.append(question.name)
                        if isinstance(question, PostUsageGroupQuestion):
                            for sub_question in question.sub_questions:
                                names.append(sub_question.name)
                duplicate_names = [k for k, v in Counter(names).items() if v > 1]
                if duplicate_names:
                    self.add_error(
                        "questions",
                        f"Question names need to be unique. Duplicates were found for tool {tool.name}: {duplicate_names}",
                    )
        return cleaned_data


@register(ToolUsageQuestions)
class ToolUsageQuestionsAdmin(admin.ModelAdmin):
    form = ToolUsageQuestionsAdminForm
    list_display = [
        "id",
        "name",
        "enabled",
        "get_tools",
        "get_projects",
        "get_users",
        "get_groups",
        "display_order",
        "questions_type",
    ]
    list_filter = [
        "enabled",
        "questions_type",
        ("only_for_tools", admin.RelatedOnlyFieldListFilter),
        ("only_for_projects", admin.RelatedOnlyFieldListFilter),
        ("only_for_users", admin.RelatedOnlyFieldListFilter),
        ("only_for_groups", admin.RelatedOnlyFieldListFilter),
    ]
    filter_horizontal = ["only_for_tools", "only_for_projects", "only_for_users", "only_for_groups"]
    readonly_fields = ["questions_preview"]
    actions = [duplicate_tool_usage_questions]
    fieldsets = (
        (
            None,
            {
                "fields": (
                    "enabled",
                    "display_order",
                    "name",
                    "only_for_tools",
                    "only_for_projects",
                    "only_for_users",
                    "only_for_groups",
                    "questions_type",
                    "questions",
                    "questions_preview",
                )
            },
        ),
    )

    def questions_preview(self, obj):
        return admin_render_dynamic_form_preview(obj, "questions")

    @display(ordering="only_for_tools", description="Tools")
    def get_tools(self, obj):
        if not obj.only_for_tools.exists():
            return "All tools"
        return mark_safe("<br>".join([tool.name for tool in obj.only_for_tools.all()]))

    @display(ordering="only_for_projects", description="Projects")
    def get_projects(self, obj):
        if not obj.only_for_projects.exists():
            return "All projects"
        return mark_safe("<br>".join([project.name for project in obj.only_for_projects.all()]))

    @display(ordering="only_for_users", description="Users")
    def get_users(self, obj):
        if not obj.only_for_users.exists():
            return "All users"
        return mark_safe("<br>".join([str(user) for user in obj.only_for_users.all()]))

    @display(ordering="only_for_groups", description="Groups")
    def get_groups(self, obj):
        if not obj.only_for_groups.exists():
            return "All groups"
        return mark_safe("<br>".join([str(group) for group in obj.only_for_groups.all()]))


@register(ToolWaitList)
class ToolWaitListAdmin(admin.ModelAdmin):
    list_select_related = ("tool", "user")
    list_display = ["tool", "user", "date_entered", "date_exited", "expired", "deleted"]
    list_filter = ["deleted", "expired", "tool"]
    autocomplete_fields = ["tool", "user"]


class ToolQualificationGroupAdminForm(forms.ModelForm):
    class Meta:
        model = ToolQualificationGroup
        fields = "__all__"

    def clean(self):
        cleaned_data = super().clean()
        tools = cleaned_data.get("tools")
        training_charge_tool = cleaned_data.get("training_charge_tool")

        if training_charge_tool and tools and training_charge_tool not in tools:
            raise forms.ValidationError(
                {"training_charge_tool": "The training charge tool must be in the list of tools."}
            )

        return cleaned_data


@register(ToolQualificationGroup)
class ToolQualificationGroupAdmin(admin.ModelAdmin):
    list_select_related = ("training_charge_tool",)
    list_display = ["name", "get_tools", "training_charge_tool"]
    filter_horizontal = ["tools"]
    autocomplete_fields = ["training_charge_tool"]
    form = ToolQualificationGroupAdminForm

    @admin.display(description="Tools", ordering="tools")
    def get_tools(self, obj: ToolQualificationGroup):
        return mark_safe("<br>".join([str(tool) for tool in obj.tools.all()]))


class AreaAdminForm(MPTTAdminForm):
    class Meta:
        model = Area
        fields = "__all__"

    area_calendar_color = forms.CharField(
        required=False,
        max_length=9,
        initial=CALENDAR_AREA_ACCESS_DEFAULT_COLOR,
        widget=forms.TextInput(attrs={"type": "color"}),
    )
    area_reservation_calendar_color = forms.CharField(
        required=False,
        max_length=9,
        initial=CALENDAR_AREA_RESERVATION_DEFAULT_COLOR,
        widget=forms.TextInput(attrs={"type": "color"}),
    )


@register(Area)
class AreaAdmin(DraggableMPTTAdmin):
    list_select_related = ("parent_area", "core_facility")
    list_display = (
        "tree_actions",
        "indented_title",
        "name",
        "parent_area",
        "category",
        "requires_reservation",
        "core_facility",
        "maximum_capacity",
        "reservation_warning",
        "buddy_system_allowed",
        "id",
    )
    filter_horizontal = ["adjustment_request_reviewers", "access_request_reviewers"]
    fieldsets = (
        (None, {"fields": ("name", "parent_area", "category", "reservation_email", "abuse_email", "core_facility")}),
        ("Additional Information", {"fields": ("area_calendar_color", "area_reservation_calendar_color")}),
        (
            "Area access",
            {
                "fields": (
                    "requires_reservation",
                    "logout_grace_period",
                    "auto_logout_time",
                    "buddy_system_allowed",
                )
            },
        ),
        (
            "Occupancy",
            {
                "fields": (
                    "maximum_capacity",
                    "count_staff_in_occupancy",
                    "count_service_personnel_in_occupancy",
                    "reservation_warning",
                )
            },
        ),
        (
            "Approval",
            {
                "fields": (
                    "adjustment_request_reviewers",
                    "facility_managers_can_review_adjustment_requests",
                    "access_request_reviewers",
                    "facility_managers_can_review_access_requests",
                )
            },
        ),
        (
            "Reservation",
            {
                "fields": (
                    "reservation_horizon",
                    "missed_reservation_threshold",
                    "late_cancellation_reservation_threshold",
                    "abuse_weight",
                )
            },
        ),
        (
            "Policy",
            {
                "fields": (
                    "policy_off_between_times",
                    "policy_off_start_time",
                    "policy_off_end_time",
                    "policy_off_weekend",
                    "minimum_usage_block_time",
                    "maximum_usage_block_time",
                    "maximum_reservations_per_day",
                    "maximum_future_reservations",
                    "minimum_time_between_reservations",
                    "maximum_future_reservation_time",
                )
            },
        ),
    )
    list_display_links = ("indented_title",)
    list_filter = (
        "requires_reservation",
        ("parent_area", TreeRelatedFieldListFilter),
        ("core_facility", admin.RelatedOnlyFieldListFilter),
    )
    search_fields = ("name",)
    actions = [rebuild_area_tree]

    mptt_level_indent = 20
    form = AreaAdminForm

    def get_fieldsets(self, request, obj: Area = None):
        """
        Remove some fieldsets if this area is a parent
        """
        if obj and not obj.is_leaf_node():
            return [i for i in self.fieldsets if i[0] not in ["Area access", "Reservation", "Policy"]]
        return super().get_fieldsets(request, obj)

    def save_model(self, request, obj: Area, form, change):
        parent_area: Area = obj.parent_area
        if parent_area:
            # if this area has a parent, that parent needs to be cleaned and updated
            parent_area.is_now_a_parent()
        super(AreaAdmin, self).save_model(request, obj, form, change)


@register(TrainingSession)
class TrainingSessionAdmin(ObjPermissionAdminMixin, ModelAdminRedirectMixin, admin.ModelAdmin):
    list_select_related = ("trainer", "trainee", "tool", "project", "usage_event")
    list_display = (
        "id",
        "trainer",
        "trainee",
        "tool",
        "project",
        "type",
        "date",
        "duration",
        "qualified",
        "usage_event",
        "waived",
    )
    list_filter = (
        "qualified",
        "date",
        "type",
        "waived",
        ("tool", admin.RelatedOnlyFieldListFilter),
        ("project__project_types", admin.RelatedOnlyFieldListFilter),
        ("project__account__type", admin.RelatedOnlyFieldListFilter),
        ("project", admin.RelatedOnlyFieldListFilter),
        ("project__account", admin.RelatedOnlyFieldListFilter),
        ("trainer", admin.RelatedOnlyFieldListFilter),
        ("trainee", admin.RelatedOnlyFieldListFilter),
    )
    date_hierarchy = "date"
    autocomplete_fields = ["trainer", "trainee", "tool", "project", "validated_by", "waived_by"]
    actions = [waive_selected_charges]

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        """We only want staff user, staff on tools and tool superusers to be possible trainers"""
        if db_field.name == "trainer":
            kwargs["queryset"] = User.objects.filter(
                Q(is_staff=True) | Q(staff_for_tools__isnull=False) | Q(superuser_for_tools__isnull=False)
            ).distinct()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


@register(StaffCharge)
class StaffChargeAdmin(ObjPermissionAdminMixin, ModelAdminRedirectMixin, admin.ModelAdmin):
    list_select_related = ("staff_member", "customer", "project", "core_facility")
    list_display = (
        "id",
        "staff_member",
        "customer",
        "project",
        "core_facility",
        "start",
        "end",
        "waived",
        "has_area_record",
        "has_usage_event",
    )
    list_filter = (
        "start",
        "waived",
        ("customer", admin.RelatedOnlyFieldListFilter),
        ("staff_member", admin.RelatedOnlyFieldListFilter),
        ("core_facility", admin.RelatedOnlyFieldListFilter),
        has_fk_filter("areaaccessrecord", "Area Record"),
        has_fk_filter("usageevent", "Usage Event"),
        ("project__project_types", admin.RelatedOnlyFieldListFilter),
        ("project__account__type", admin.RelatedOnlyFieldListFilter),
        ("project", admin.RelatedOnlyFieldListFilter),
        ("project__account", admin.RelatedOnlyFieldListFilter),
    )
    date_hierarchy = "start"
    autocomplete_fields = ["staff_member", "customer", "project", "validated_by", "waived_by"]
    actions = [waive_selected_charges]
    search_fields = ["=id"]

    @admin.display(boolean=True, description="Usage Event")
    def has_usage_event(self, obj) -> bool:
        return obj.usageevent_set.exists()

    @admin.display(boolean=True, description="Area Record")
    def has_area_record(self, obj) -> bool:
        return obj.areaaccessrecord_set.exists()


@register(AreaAccessRecord)
class AreaAccessRecordAdmin(ObjPermissionAdminMixin, ModelAdminRedirectMixin, admin.ModelAdmin):
    list_select_related = ("customer", "area", "project")
    list_display = ("id", "customer", "area", "project", "start", "end", "waived", "has_staff_charge")
    list_filter = (
        ("area", TreeRelatedFieldListFilter),
        "start",
        "waived",
        has_fk_filter("staff_charge", "Staff Charge"),
        ("project__project_types", admin.RelatedOnlyFieldListFilter),
        ("project__account__type", admin.RelatedOnlyFieldListFilter),
        ("project", admin.RelatedOnlyFieldListFilter),
        ("project__account", admin.RelatedOnlyFieldListFilter),
    )
    date_hierarchy = "start"
    autocomplete_fields = ["customer", "project", "validated_by", "waived_by", "staff_charge"]
    readonly_fields = ["has_ended"]
    actions = [waive_selected_charges]

    @admin.display(boolean=True, description="Staff Charge")
    def has_staff_charge(self, obj) -> bool:
        return obj.staff_charge_id is not None


@register(Configuration)
class ConfigurationAdmin(admin.ModelAdmin):
    list_select_related = ("tool",)
    list_display = (
        "id",
        "tool",
        "is_tool_visible",
        "name",
        "enabled",
        "qualified_users_are_maintainers",
        "display_order",
        "exclude_from_configuration_agenda",
    )
    list_filter = ["enabled", ("tool", admin.RelatedOnlyFieldListFilter), "tool__visible"]
    filter_horizontal = ("maintainers",)
    actions = [duplicate_configuration]
    autocomplete_fields = ["tool"]

    @admin.display(ordering="tool__visible", description="Tool visibility")
    def is_tool_visible(self, obj: Configuration):
        return obj.tool.get_visible_display()


@register(ConfigurationHistory)
class ConfigurationHistoryAdmin(admin.ModelAdmin):
    list_select_related = ("configuration__tool", "user")
    list_display = ("id", "configuration", "user", "modification_time", "slot")
    date_hierarchy = "modification_time"
    autocomplete_fields = ["user"]


class AccountAdminForm(forms.ModelForm):
    class Meta:
        model = Account
        fields = "__all__"

    managers = forms.ModelMultipleChoiceField(
        queryset=User.objects.all(),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="Managers", is_stacked=False),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        set_reverse_many_to_many_admin_field(self, "managers", "manager_set")


@register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_select_related = ("type",)
    list_display = ("name", "id", "active", "type", "start_date", "get_managers")
    search_fields = ("name",)
    list_filter = ("active", ("type", admin.RelatedOnlyFieldListFilter), "start_date")
    form = AccountAdminForm

    @display(description="Managers", ordering="manager_set")
    def get_managers(self, account: Account):
        return mark_safe("<br>".join([manager.get_name() for manager in account.manager_set.all()]))

    def save_model(self, request, obj, form, change):
        """Audit account and project active status."""
        super(AccountAdmin, self).save_model(request, obj, form, change)
        record_active_state(request, obj, form, "active", not change)
        if "managers" in form.changed_data:
            obj.manager_set.set(form.cleaned_data["managers"])


class ProjectAdminForm(forms.ModelForm):
    class Meta:
        model = Project
        fields = "__all__"

    project_calendar_color = forms.CharField(
        required=False,
        max_length=9,
        initial=CALENDAR_PROJECT_DEFAULT_COLOR,
        widget=forms.TextInput(attrs={"type": "color"}),
    )

    members = forms.ModelMultipleChoiceField(
        queryset=User.objects.all(),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="Users", is_stacked=False),
    )

    managers = forms.ModelMultipleChoiceField(
        queryset=User.objects.all(),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="Principal investigators", is_stacked=False),
    )

    def __init__(self, *args, **kwargs):
        super(ProjectAdminForm, self).__init__(*args, **kwargs)
        if "application_identifier" in self.fields:
            self.fields["application_identifier"].label = ProjectsAccountsCustomization.get(
                "project_application_identifier_name"
            )
        if "managers" in self.fields:
            project_managers_name = capfirst(ProjectsAccountsCustomization.get_project_manager_name(plural=True))
            self.fields["managers"].label = project_managers_name
            self.fields["managers"].widget.verbose_name = project_managers_name
        set_reverse_many_to_many_admin_field(self, "members", "user_set")
        set_reverse_many_to_many_admin_field(self, "managers", "manager_set")

    def clean_project_types(self):
        data = self.cleaned_data["project_types"]
        if not ProjectsAccountsCustomization.get_bool("project_type_allow_multiple") and data.count() > 1:
            self.add_error(
                "project_types", f"Only one project type is allowed. Go to Customizations to allow multiple."
            )
        return data


class ProjectDocumentsInline(DocumentModelAdmin):
    model = ProjectDocuments


@register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_select_related = ("account",)
    list_display = (
        "name",
        "id",
        "get_application_identifier",
        "account",
        "active",
        "get_managers",
        "get_project_types",
        "start_date",
    )
    filter_horizontal = ("only_allow_tools", "project_types")
    search_fields = ("name", "application_identifier", "account__name")
    list_filter = (
        "active",
        ("account", admin.RelatedOnlyFieldListFilter),
        "start_date",
        ("manager_set", admin.RelatedOnlyFieldListFilter),
        ("project_types", admin.RelatedOnlyFieldListFilter),
    )
    inlines = [ProjectDocumentsInline]
    form = ProjectAdminForm
    autocomplete_fields = ["account"]

    @display(ordering="application_identifier")
    def get_application_identifier(self, project: Project):
        return project.application_identifier

    @display(description="PIs", ordering="manager_set")
    def get_managers(self, project: Project):
        return mark_safe("<br>".join([manager.get_name() for manager in project.manager_set.all()]))

    @display(description="Project type(s)", ordering="project_types")
    def get_project_types(self, project: Project):
        return mark_safe("<br>".join([project_type.name for project_type in project.project_types.all()]))

    def save_model(self, request, obj, form, change):
        """
        Audit project creation and modification. Also save any project membership changes explicitly.
        """
        record_remote_many_to_many_changes_and_save(
            request, obj, form, change, "members", super(ProjectAdmin, self).save_model
        )
        # Make a history entry if a project has been moved under an account.
        # This applies to newly created projects and project ownership reassignment.
        if "account" in form.changed_data:
            # Create a membership removal entry for the project if it used to belong to another account:
            if change:
                previous_account = MembershipHistory()
                previous_account.authorizer = request.user
                previous_account.child_content_object = obj
                previous_account.parent_content_object = Account.objects.get(pk=form.initial["account"])
                previous_account.action = MembershipHistory.Action.REMOVED
                previous_account.save()

            # Create a membership addition entry for the project with its current account.
            current_account = MembershipHistory()
            current_account.authorizer = request.user
            current_account.child_content_object = obj
            current_account.parent_content_object = obj.account
            current_account.action = MembershipHistory.Action.ADDED
            current_account.save()

        # Record whether the project is active or not.
        record_active_state(request, obj, form, "active", not change)

        if "managers" in form.changed_data:
            obj.manager_set.set(form.cleaned_data["managers"])


class ConfigurationOptionInline(admin.TabularInline):
    model = ConfigurationOption
    extra = 0


@register(Reservation)
class ReservationAdmin(ObjPermissionAdminMixin, ModelAdminRedirectMixin, admin.ModelAdmin):
    list_display = (
        "id",
        "user",
        "creator",
        "tool",
        "area",
        "project",
        "start",
        "end",
        "duration_rounded",
        "cancelled",
        "missed",
        "shortened",
        "waived",
    )
    readonly_fields = ("descendant",)
    list_select_related = ("user", "creator", "tool", "area", "project")
    list_filter = (
        "cancelled",
        "missed",
        "shortened",
        "waived",
        ("tool", admin.RelatedOnlyFieldListFilter),
        ("area", TreeRelatedFieldListFilter),
        ("user", admin.RelatedOnlyFieldListFilter),
        ("project__project_types", admin.RelatedOnlyFieldListFilter),
        ("project__account__type", admin.RelatedOnlyFieldListFilter),
        ("project", admin.RelatedOnlyFieldListFilter),
        ("project__account", admin.RelatedOnlyFieldListFilter),
    )
    date_hierarchy = "start"
    inlines = [ConfigurationOptionInline]
    autocomplete_fields = ["user", "creator", "tool", "area", "project", "cancelled_by", "validated_by", "waived_by"]
    actions = [waive_selected_charges]


class ReservationQuestionsForm(forms.ModelForm):
    class Meta:
        model = ReservationQuestions
        fields = "__all__"

    class Media:
        js = ("admin/dynamic_form_preview/dynamic_form_preview.js",)
        css = {"": ("admin/dynamic_form_preview/dynamic_form_preview.css",)}

    def clean_questions(self):
        questions = self.cleaned_data["questions"]
        try:
            return json.dumps(json.loads(questions), indent=4)
        except:
            pass
        return questions

    def clean(self):
        cleaned_data = super().clean()
        tool_reservations = cleaned_data.get("tool_reservations")
        only_tools = cleaned_data.get("only_for_tools")
        area_reservations = cleaned_data.get("area_reservations")
        only_areas = cleaned_data.get("only_for_areas")
        if not tool_reservations and not area_reservations:
            self.add_error("tool_reservations", "Reservation questions have to apply to tool and/or area reservations")
            self.add_error("area_reservations", "Reservation questions have to apply to tool and/or area reservations")
        if not tool_reservations and only_tools:
            self.add_error(
                "tool_reservations", "You cannot restrict tools these questions apply to without enabling it for tools"
            )
        if not area_reservations and only_areas:
            self.add_error(
                "area_reservations", "You cannot restrict areas these questions apply to without enabling it for areas"
            )
        return cleaned_data


@register(ReservationQuestions)
class ReservationQuestionsAdmin(admin.ModelAdmin):
    form = ReservationQuestionsForm
    filter_horizontal = ("only_for_tools", "only_for_areas", "only_for_projects")
    readonly_fields = ("questions_preview",)
    list_filter = ["enabled", "tool_reservations", "area_reservations"]
    list_display = ["name", "enabled", "tool_reservations", "area_reservations"]
    fieldsets = (
        (
            None,
            {
                "fields": (
                    "enabled",
                    "name",
                    "questions",
                    "questions_preview",
                    "tool_reservations",
                    "only_for_tools",
                    "area_reservations",
                    "only_for_areas",
                    "only_for_projects",
                )
            },
        ),
    )

    def questions_preview(self, obj):
        return admin_render_dynamic_form_preview(obj, "questions")


@register(UsageEvent)
class UsageEventAdmin(ObjPermissionAdminMixin, ModelAdminRedirectMixin, admin.ModelAdmin):
    list_select_related = ("tool", "user", "operator", "project")
    list_display = (
        "id",
        "tool",
        "user",
        "operator",
        "project",
        "start",
        "end",
        "duration",
        "remote_work",
        "waived",
        "has_staff_charge",
        "has_consumable_withdraw",
    )
    list_filter = (
        "remote_work",
        "training",
        "start",
        "end",
        "waived",
        has_fk_filter("staff_charge", "Staff Charge"),
        has_fk_filter("consumablewithdraw", "Consumable Withdraw"),
        ("tool", admin.RelatedOnlyFieldListFilter),
        ("project__project_types", admin.RelatedOnlyFieldListFilter),
        ("project__account__type", admin.RelatedOnlyFieldListFilter),
        ("project", admin.RelatedOnlyFieldListFilter),
        ("project__account", admin.RelatedOnlyFieldListFilter),
    )
    date_hierarchy = "start"
    autocomplete_fields = ["tool", "user", "operator", "project", "validated_by", "waived_by", "staff_charge"]
    readonly_fields = ["has_ended"]
    actions = [waive_selected_charges]
    search_fields = ["user__username", "user__first_name", "user__last_name", "tool__name"]

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.annotate(_has_consumables=Exists(ConsumableWithdraw.objects.filter(usage_event=OuterRef("pk"))))

    @admin.display(boolean=True, description="Staff Charge")
    def has_staff_charge(self, obj) -> bool:
        return obj.staff_charge_id is not None

    @admin.display(boolean=True, description="Consumable Withdraw")
    def has_consumable_withdraw(self, obj) -> bool:
        return getattr(obj, "_has_consumables", obj.consumablewithdraw_set.exists())


@register(Consumable)
class ConsumableAdmin(admin.ModelAdmin):
    list_select_related = ("category", "core_facility")
    list_display = (
        "name",
        "quantity",
        "category",
        "core_facility",
        "visible",
        "reusable",
        "allow_self_checkout",
        "reminder_threshold",
        "reminder_email",
        "id",
    )
    list_filter = (
        "visible",
        ("category", admin.RelatedOnlyFieldListFilter),
        "reusable",
        "allow_self_checkout",
        ("core_facility", admin.RelatedOnlyFieldListFilter),
    )
    filter_horizontal = ["self_checkout_only_users"]
    search_fields = ("name",)
    readonly_fields = ("reminder_threshold_reached",)


@register(ConsumableCategory)
class ConsumableCategoryAdmin(admin.ModelAdmin):
    list_display = ("name",)


@register(ConsumableWithdraw)
class ConsumableWithdrawAdmin(ObjPermissionAdminMixin, ModelAdminRedirectMixin, admin.ModelAdmin):
    list_display = ("id", "customer", "merchant", "consumable", "quantity", "project", "date", "waived")
    list_select_related = ("customer", "merchant", "consumable", "project")
    list_filter = (
        "date",
        "waived",
        ("consumable__category", admin.RelatedOnlyFieldListFilter),
        ("consumable", admin.RelatedOnlyFieldListFilter),
        ("project__project_types", admin.RelatedOnlyFieldListFilter),
        ("project__account__type", admin.RelatedOnlyFieldListFilter),
        ("project", admin.RelatedOnlyFieldListFilter),
        ("project__account", admin.RelatedOnlyFieldListFilter),
    )
    date_hierarchy = "date"
    autocomplete_fields = ["customer", "merchant", "consumable", "project", "validated_by", "waived_by", "usage_event"]
    actions = [waive_selected_charges]


@register(RecurringConsumableCharge)
class RecurringConsumableChargeAdmin(admin.ModelAdmin):
    list_select_related = ("customer", "project")
    form = RecurringConsumableChargeForm
    list_display = ("name", "customer", "project", "get_recurrence_display", "last_charge", "next_charge")
    list_filter = (("customer", admin.RelatedOnlyFieldListFilter),)
    readonly_fields = ("last_charge", "last_updated", "last_updated_by")
    autocomplete_fields = ["customer", "consumable", "project"]

    def save_model(self, request, obj: RecurringConsumableCharge, form, change):
        obj.save_with_user(request.user)


class InterlockCardAdminForm(forms.ModelForm):
    class Meta:
        model = InterlockCard
        widgets = {"password": forms.PasswordInput(render_value=True)}
        fields = "__all__"

    def clean_extra_args(self):
        extra_args = self.cleaned_data["extra_args"]
        try:
            return json.dumps(json.loads(extra_args), indent=4)
        except:
            pass
        return extra_args

    def clean(self):
        if any(self.errors):
            return
        cleaned_data = super().clean()
        category = cleaned_data["category"]
        from NEMO import interlocks

        interlocks.get(category, False).clean_interlock_card(self)
        return cleaned_data


@register(InterlockCard)
class InterlockCardAdmin(admin.ModelAdmin):
    search_fields = ["name", "server"]
    form = InterlockCardAdminForm
    list_display = ("name", "enabled", "server", "port", "number", "category", "even_port", "odd_port")
    actions = [disable_selected_cards, enable_selected_cards]


class InterlockAdminForm(forms.ModelForm):
    class Meta:
        model = Interlock
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if hasattr(self.instance, "card"):
            from NEMO import interlocks

            category = self.instance.card.category
            if "channel" in self.fields:
                self.fields["channel"].label = interlocks.get(category, False).channel_name
            if "unit_id" in self.fields:
                self.fields["unit_id"].label = interlocks.get(category, False).unit_id_name

    def clean(self):
        if any(self.errors):
            return
        cleaned_data = super().clean()
        from NEMO import interlocks

        category = self.cleaned_data["card"].category
        interlocks.get(category, False).clean_interlock(self)
        return cleaned_data


@register(Interlock)
class InterlockAdmin(admin.ModelAdmin):
    list_select_related = ("card", "tool", "door")
    search_fields = ["name", "card__name", "card__server"]
    form = InterlockAdminForm
    list_display = (
        "id",
        "name",
        "get_card_enabled",
        "card",
        "channel",
        "unit_id",
        "state",
        "tool",
        "door",
        "most_recent_reply_time",
    )
    list_filter = (
        "card__enabled",
        ("card", admin.RelatedOnlyFieldListFilter),
        "state",
        ("tool", admin.RelatedOnlyFieldListFilter),
        ("door", admin.RelatedOnlyFieldListFilter),
    )
    actions = [
        lock_selected_interlocks,
        unlock_selected_interlocks,
        synchronize_with_tool_usage,
        create_next_interlock,
        csv_interlock_status_report,
    ]
    readonly_fields = ["state", "most_recent_reply", "most_recent_reply_time"]
    autocomplete_fields = ["card"]

    @display(boolean=True, ordering="card__enabled", description="Card Enabled")
    def get_card_enabled(self, obj):
        return obj.card.enabled


@register(InterlockCardCategory)
class InterlockCardCategoryAdmin(admin.ModelAdmin):
    list_display = ("name",)


@register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_select_related = ("tool", "creator", "problem_category", "resolution_category")
    list_display = (
        "id",
        "title",
        "urgency",
        "tool",
        "creator",
        "creation_time",
        "last_updated",
        "problem_category",
        "cancelled",
        "resolved",
        "resolution_category",
    )
    list_filter = (
        "urgency",
        "resolved",
        "cancelled",
        "safety_hazard",
        "creation_time",
        ("tool", admin.RelatedOnlyFieldListFilter),
        ("creator", admin.RelatedOnlyFieldListFilter),
    )
    date_hierarchy = "creation_time"
    autocomplete_fields = ["tool", "creator", "last_updated_by", "resolver", "duplicate_of"]
    search_fields = ["=id", "title", "tool__name", "creator__first_name", "creator__last_name", "creator__username"]


@register(TaskCategory)
class TaskCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "stage")


@register(TaskStatus)
class TaskStatusAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "notify_primary_tool_owner",
        "notify_backup_tool_owners",
        "notify_tool_staff",
        "notify_tool_notification_email",
        "custom_notification_email_address",
    )


@register(TaskHistory)
class TaskHistoryAdmin(admin.ModelAdmin):
    list_select_related = ("task", "user")
    list_display = ("id", "task", "status", "time", "user")
    readonly_fields = ("time",)
    date_hierarchy = "time"
    autocomplete_fields = ["user"]


@register(TaskImages)
class TaskImagesAdmin(admin.ModelAdmin):
    list_select_related = ("task__tool",)
    list_display = ("id", "get_tool", "task", "uploaded_at")
    readonly_fields = ["uploaded_at"]

    @admin.display(ordering="tool", description="Tool Name")
    def get_tool(self, task_image: TaskImages):
        return task_image.task.tool.name


@register(Comment)
class CommentAdmin(admin.ModelAdmin):
    list_select_related = ("tool", "author", "hidden_by")
    list_display = (
        "id",
        "tool",
        "author",
        "creation_date",
        "expiration_date",
        "visible",
        "staff_only",
        "pinned",
        "hidden_by",
        "hide_date",
    )
    list_filter = ("visible", "creation_date", ("tool", admin.RelatedOnlyFieldListFilter), "staff_only", "pinned")
    date_hierarchy = "creation_date"
    search_fields = ("content",)
    autocomplete_fields = ["author", "tool", "hidden_by"]


@register(Resource)
class ResourceAdmin(admin.ModelAdmin):
    list_select_related = ("category",)
    list_display = ("name", "category", "available")
    list_filter = ("available", "category")
    filter_horizontal = ("fully_dependent_tools", "partially_dependent_tools", "dependent_areas")
    search_fields = ("name", "category__name", "restriction_message")


@register(ActivityHistory)
class ActivityHistoryAdmin(admin.ModelAdmin):
    list_select_related = ("content_type", "authorizer")
    list_display = ("__str__", "get_item", "action", "date", "authorizer")
    list_filter = (
        "action",
        ("content_type", admin.RelatedOnlyFieldListFilter),
    )
    date_hierarchy = "date"

    @admin.display(description="Item")
    def get_item(self, obj: ActivityHistory):
        return admin_get_item(obj.content_type, obj.object_id)


@register(MembershipHistory)
class MembershipHistoryAdmin(admin.ModelAdmin):
    list_select_related = ("parent_content_type", "child_content_type", "authorizer")
    list_display = (
        "__str__",
        "get_parent",
        "action",
        "get_child",
        "date",
        "authorizer",
    )
    list_filter = (
        ("parent_content_type", admin.RelatedOnlyFieldListFilter),
        ("child_content_type", admin.RelatedOnlyFieldListFilter),
    )
    date_hierarchy = "date"
    autocomplete_fields = ["authorizer"]

    @admin.display(description="Parent")
    def get_parent(self, obj: MembershipHistory):
        return admin_get_item(obj.parent_content_type, obj.parent_object_id)

    @admin.display(description="Child")
    def get_child(self, obj: MembershipHistory):
        return admin_get_item(obj.child_content_type, obj.child_object_id)


@register(UserPreferences)
class UserPreferencesAdmin(admin.ModelAdmin):
    list_select_related = ("user",)
    list_display = ("user",)
    search_fields = [
        "user__first_name",
        "user__last_name",
        "user__username",
    ]
    filter_horizontal = ["tool_freed_time_notifications", "tool_task_notifications"]
    form = UserPreferencesForm


class UserAdminForm(forms.ModelForm):
    class Meta:
        model = User
        fields = "__all__"

    tool_qualifications = forms.ModelMultipleChoiceField(
        label="Qualifications",
        queryset=Tool.objects.filter(parent_tool__isnull=True),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="tools", is_stacked=False),
    )

    backup_owner_on_tools = forms.ModelMultipleChoiceField(
        queryset=Tool.objects.filter(parent_tool__isnull=True),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="tools", is_stacked=False),
    )

    superuser_on_tools = forms.ModelMultipleChoiceField(
        queryset=Tool.objects.filter(parent_tool__isnull=True),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="tools", is_stacked=False),
    )

    staff_on_tools = forms.ModelMultipleChoiceField(
        label="Act as staff on tools",
        queryset=Tool.objects.filter(parent_tool__isnull=True),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="tools", is_stacked=False),
    )

    adjustment_request_reviewer_on_tools = forms.ModelMultipleChoiceField(
        queryset=Tool.objects.filter(parent_tool__isnull=True),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="tools", is_stacked=False),
        help_text="Select the tools for which this user can approve/deny adjustment requests.",
    )

    adjustment_request_reviewer_on_areas = forms.ModelMultipleChoiceField(
        queryset=Area.objects.all(),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="areas", is_stacked=False),
        help_text="Select the areas for which this user can approve/deny adjustment requests.",
    )

    access_request_reviewer_on_areas = forms.ModelMultipleChoiceField(
        queryset=Area.objects.all(),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="areas", is_stacked=False),
        help_text="Select the areas for which this user can approve/deny access requests.",
    )

    primary_owner_on_tools = forms.ModelMultipleChoiceField(
        queryset=Tool.objects.filter(parent_tool__isnull=True),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="tools (readonly)", is_stacked=False, attrs={"disabled": True}),
        disabled=True,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["training_required"].label = f'{ApplicationCustomization.get("facility_rules_name")} required'
        if "managed_projects" in self.fields:
            self.fields["managed_projects"].help_text = (
                f"Select the projects for which this user is one of the {ProjectsAccountsCustomization.get_project_manager_name(plural=True)}."
            )
        set_reverse_many_to_many_admin_field(self, "tool_qualifications", "qualifications")
        set_reverse_many_to_many_admin_field(self, "backup_owner_on_tools", "backup_for_tools")
        set_reverse_many_to_many_admin_field(self, "superuser_on_tools", "superuser_for_tools")
        set_reverse_many_to_many_admin_field(self, "staff_on_tools", "staff_for_tools")
        set_reverse_many_to_many_admin_field(
            self, "adjustment_request_reviewer_on_tools", "adjustment_request_reviewer_on_tools"
        )
        set_reverse_many_to_many_admin_field(
            self, "adjustment_request_reviewer_on_areas", "adjustment_request_reviewer_on_areas"
        )
        set_reverse_many_to_many_admin_field(
            self, "access_request_reviewer_on_areas", "access_request_reviewer_on_areas"
        )
        set_reverse_many_to_many_admin_field(self, "primary_owner_on_tools", "primary_tool_owner")

    def clean_managed_users(self):
        managed_users = self.cleaned_data["managed_users"]
        if self.instance.pk in [s.pk for s in managed_users]:
            raise forms.ValidationError("User cannot supervise themselves.")
        return managed_users


class UserDocumentsInline(DocumentModelAdmin):
    model = UserDocuments


class UserChecklistInline(admin.TabularInline):
    """These are part of the user's information, so rely on the user permissions rather than the through model's"""

    extra = 0

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm("NEMO.view_user") or request.user.has_perm("NEMO.change_user")

    def has_add_permission(self, request, obj=None):
        return request.user.has_perm("NEMO.change_user" if obj else "NEMO.add_user")

    def has_change_permission(self, request, obj=None):
        return request.user.has_perm("NEMO.change_user")

    def has_delete_permission(self, request, obj=None):
        return request.user.has_perm("NEMO.change_user")


class UserOnboardingPhaseInline(UserChecklistInline):
    model = UserOnboardingPhase


class UserSafetyTrainingInline(UserChecklistInline):
    model = UserSafetyTraining


@register(User)
class UserAdmin(admin.ModelAdmin):
    form = UserAdminForm
    inlines = [UserOnboardingPhaseInline, UserSafetyTrainingInline, UserDocumentsInline]
    filter_horizontal = (
        "groups",
        "user_permissions",
        "projects",
        "managed_projects",
        "managed_accounts",
        "managed_users",
        "physical_access_levels",
    )
    fieldsets = (
        (
            "Personal information",
            {"fields": ("first_name", "last_name", "username", "email", "badge_number", "type", "domain", "notes")},
        ),
        (
            "Permissions",
            {
                "fields": (
                    "is_active",
                    "is_staff",
                    "is_user_office",
                    "is_accounting_officer",
                    "is_service_personnel",
                    "is_technician",
                    "is_facility_manager",
                    "is_superuser",
                    "training_required",
                    "groups",
                    "user_permissions",
                    "physical_access_levels",
                )
            },
        ),
        ("Important dates", {"fields": ("date_joined", "last_login", "access_expiration")}),
        (
            "Facility information",
            {
                "fields": (
                    "tool_qualifications",
                    "primary_owner_on_tools",
                    "backup_owner_on_tools",
                    "staff_on_tools",
                    "superuser_on_tools",
                    "adjustment_request_reviewer_on_tools",
                    "adjustment_request_reviewer_on_areas",
                    "access_request_reviewer_on_areas",
                    "projects",
                    "managed_projects",
                    "managed_accounts",
                    "managed_users",
                )
            },
        ),
    )
    search_fields = ("first_name", "last_name", "username", "email")
    list_display = (
        "username",
        "first_name",
        "last_name",
        "email",
        "is_active",
        "access_expiration",
        "domain",
        "is_staff",
        "is_user_office",
        "is_accounting_officer",
        "is_technician",
        "is_service_personnel",
        "is_facility_manager",
        "is_superuser",
        "date_joined",
        "last_login",
    )
    list_filter = (
        "is_active",
        "access_expiration",
        "domain",
        "is_staff",
        "is_user_office",
        "is_accounting_officer",
        "is_facility_manager",
        "is_superuser",
        "is_technician",
        "is_service_personnel",
        "date_joined",
        "last_login",
    )

    def save_model(self, request, obj, form, change):
        """Audit project membership and qualifications when a user is saved."""
        super(UserAdmin, self).save_model(request, obj, form, change)
        record_local_many_to_many_changes(request, obj, form, "projects")
        record_local_many_to_many_changes(request, obj, form, "qualifications", "tool_qualifications")
        record_local_many_to_many_changes(request, obj, form, "physical_access_levels")
        record_local_many_to_many_changes(request, obj, form, "managed_users")
        record_active_state(request, obj, form, "is_active", not change)
        if "tool_qualifications" in form.changed_data:
            obj.qualifications.set(form.cleaned_data["tool_qualifications"])
        if "backup_owner_on_tools" in form.changed_data:
            obj.backup_for_tools.set(form.cleaned_data["backup_owner_on_tools"])
        if "superuser_on_tools" in form.changed_data:
            obj.superuser_for_tools.set(form.cleaned_data["superuser_on_tools"])
        if "staff_on_tools" in form.changed_data:
            obj.staff_for_tools.set(form.cleaned_data["staff_on_tools"])
        if "adjustment_request_reviewer_on_tools" in form.changed_data:
            obj.adjustment_request_reviewer_on_tools.set(form.cleaned_data["adjustment_request_reviewer_on_tools"])
        if "adjustment_request_reviewer_on_areas" in form.changed_data:
            obj.adjustment_request_reviewer_on_areas.set(form.cleaned_data["adjustment_request_reviewer_on_areas"])
        if "access_request_reviewer_on_areas" in form.changed_data:
            obj.access_request_reviewer_on_areas.set(form.cleaned_data["access_request_reviewer_on_areas"])


@register(PhysicalAccessLog)
class PhysicalAccessLogAdmin(admin.ModelAdmin):
    list_select_related = ("user", "door")
    list_display = ("user", "door", "time", "result")
    list_filter = (("door", admin.RelatedOnlyFieldListFilter), "result")
    search_fields = ("user__first_name", "user__last_name", "user__username", "door__name")
    date_hierarchy = "time"

    def has_delete_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@register(SafetyIssue)
class SafetyIssueAdmin(admin.ModelAdmin):
    list_select_related = ("reporter", "resolver")
    list_display = ("id", "reporter", "creation_time", "visible", "resolved", "resolution_time", "resolver")
    list_filter = (
        "resolved",
        "visible",
        "creation_time",
        "resolution_time",
        ("reporter", admin.RelatedOnlyFieldListFilter),
    )
    readonly_fields = ("creation_time", "resolution_time")
    search_fields = ("location", "concern", "progress", "resolution")
    autocomplete_fields = ["reporter", "resolver"]


@register(SafetyCategory)
class SafetyCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "display_order")


class SafetyItemDocumentsInline(DocumentModelAdmin):
    model = SafetyItemDocuments


@register(SafetyItem)
class SafetyItemAdmin(admin.ModelAdmin):
    inlines = [SafetyItemDocumentsInline]
    list_display = ("name", "category", "get_documents_number")
    list_filter = (("category", admin.RelatedOnlyFieldListFilter),)

    @display(description="Documents")
    def get_documents_number(self, obj: SafetyItem):
        return SafetyItemDocuments.objects.filter(safety_item=obj).count()


@register(StaffKnowledgeBaseCategory)
class StaffKnowledgeBaseCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "display_order")


class StaffKnowledgeBaseItemDocumentsInline(DocumentModelAdmin):
    model = StaffKnowledgeBaseItemDocuments


@register(StaffKnowledgeBaseItem)
class StaffKnowledgeBaseItemAdmin(admin.ModelAdmin):
    inlines = [StaffKnowledgeBaseItemDocumentsInline]
    list_display = ("name", "category", "get_documents_number")
    list_filter = (("category", admin.RelatedOnlyFieldListFilter),)

    @display(description="Documents")
    def get_documents_number(self, obj: StaffKnowledgeBaseItem):
        return StaffKnowledgeBaseItemDocuments.objects.filter(item=obj).count()


@register(UserKnowledgeBaseCategory)
class UserKnowledgeBaseCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "display_order")


class UserKnowledgeBaseItemDocumentsInline(DocumentModelAdmin):
    model = UserKnowledgeBaseItemDocuments


@register(UserKnowledgeBaseItem)
class UserKnowledgeBaseItemAdmin(admin.ModelAdmin):
    inlines = [UserKnowledgeBaseItemDocumentsInline]
    list_display = ("name", "category", "get_documents_number")
    list_filter = (("category", admin.RelatedOnlyFieldListFilter),)

    @display(description="Documents")
    def get_documents_number(self, obj: UserKnowledgeBaseItem):
        return UserKnowledgeBaseItemDocuments.objects.filter(item=obj).count()


class DoorAdminForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super(DoorAdminForm, self).__init__(*args, **kwargs)
        # Limit interlock selection to ones not already linked (and exclude current one)
        if "interlock" in self.fields:
            self.fields["interlock"].queryset = Interlock.objects.filter(
                Q(id=self.instance.interlock_id) | Q(tool__isnull=True, door__isnull=True)
            )


@register(Door)
class DoorAdmin(admin.ModelAdmin):
    list_select_related = ("interlock",)
    list_display = ("name", "get_areas", "interlock", "get_absolute_url", "id")
    form = DoorAdminForm
    filter_horizontal = ["areas"]

    @display(description="Areas", ordering="areas")
    def get_areas(self, door: Door):
        return mark_safe("<br>".join([area.name for area in door.areas.order_by("name")]))


@register(AlertCategory)
class AlertCategoryAdmin(admin.ModelAdmin):
    list_display = ("name",)


class AlertAdminForm(forms.ModelForm):
    contents = forms.CharField(widget=forms.Textarea(attrs={"rows": 3, "cols": 50}))

    class Meta:
        model = Alert
        fields = "__all__"


@register(Alert)
class AlertAdmin(admin.ModelAdmin):
    list_select_related = ("creator", "user")
    list_display = (
        "title",
        "category",
        "creation_time",
        "creator",
        "debut_time",
        "expiration_time",
        "user",
        "dismissible",
        "expired",
        "deleted",
    )
    list_filter = ("category", "dismissible", "expired", "deleted")
    date_hierarchy = "creation_time"
    form = AlertAdminForm


class PhysicalAccessLevelForm(forms.ModelForm):
    class Meta:
        model = PhysicalAccessLevel
        fields = "__all__"

    class Media:
        js = ("admin/physical_access_level/access_level.js",)

    authorized_users = forms.ModelMultipleChoiceField(
        queryset=User.objects.all(),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="Users", is_stacked=False),
    )

    closures = forms.ModelMultipleChoiceField(
        queryset=Closure.objects.all(),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="Closures", is_stacked=False),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        set_reverse_many_to_many_admin_field(self, "authorized_users", "user_set")
        set_reverse_many_to_many_admin_field(self, "closures", "closure_set")

    def clean(self):
        cleaned_data = super().clean()
        schedule = cleaned_data.get("schedule")
        if schedule == PhysicalAccessLevel.Schedule.WEEKDAYS:
            start_date = cleaned_data.get("weekdays_start_time")
            end_date = cleaned_data.get("weekdays_end_time")
            if not start_date:
                self.add_error("weekdays_start_time", "Start time is required for weekdays.")
            if not end_date:
                self.add_error("weekdays_end_time", "End time is required for weekdays.")
        else:
            cleaned_data["weekdays_start_time"] = None
            cleaned_data["weekdays_end_time"] = None
        return cleaned_data


@register(PhysicalAccessLevel)
class PhysicalAccessLevelAdmin(admin.ModelAdmin):
    list_select_related = ("area",)
    search_fields = ["name", "area__name"]
    form = PhysicalAccessLevelForm
    list_display = ("name", "area", "get_schedule_display_with_times", "allow_staff_access", "allow_user_request")
    list_filter = (("area", TreeRelatedFieldListFilter), "allow_staff_access", "allow_user_request")

    def save_model(self, request, obj, form, change):
        """
        Explicitly record any membership changes.
        """
        record_remote_many_to_many_changes_and_save(request, obj, form, change, "authorized_users", super().save_model)
        if "closures" in form.changed_data:
            obj.closure_set.set(form.cleaned_data["closures"])


class ClosureTimeInline(admin.TabularInline):
    model = ClosureTime
    formset = AtLeastOneRequiredInlineFormSet
    min_num = 1
    extra = 1


class ClosureAdminForm(forms.ModelForm):
    def clean(self):
        if any(self.errors):
            return
        cleaned_data = super().clean()
        alert_template = cleaned_data.get("alert_template")
        alert_days_before = cleaned_data.get("alert_days_before")
        if alert_days_before is not None and not alert_template:
            self.add_error("alert_template", "Please provide an alert message")
        if alert_template:
            if alert_days_before is None:
                self.add_error("alert_days_before", "Please select when the alert should be displayed")
            try:
                validate_closure = Closure()
                validate_closure.name = cleaned_data.get("name")
                validate_closure.alert_template = alert_template
                validate_closure.staff_absent = cleaned_data.get("staff_absent")
                access_levels = cleaned_data.get("physical_access_levels")
                closure_time = ClosureTime()
                closure_time.closure = validate_closure
                closure_time.start_time = datetime.datetime.now()
                closure_time.end_time = datetime.datetime.now()
                closure_time.alert_contents(access_levels=access_levels)
            except Exception as template_exception:
                self.add_error("alert_template", str(template_exception))

    class Meta:
        model = Closure
        fields = "__all__"

    class Media:
        js = ("admin/time_options_override.js",)


@register(Closure)
class ClosureAdmin(admin.ModelAdmin):
    inlines = [ClosureTimeInline]
    form = ClosureAdminForm
    list_display = ("name", "alert_days_before", "get_times_display", "staff_absent", "notify_managers_last_occurrence")
    filter_horizontal = ("physical_access_levels",)
    list_filter = (
        ("physical_access_levels__area", TreeRelatedFieldListFilter),
        "staff_absent",
        "notify_managers_last_occurrence",
    )
    readonly_fields = ("alert_preview",)
    fieldsets = (
        (
            None,
            {
                "fields": (
                    "name",
                    "alert_days_before",
                    "alert_template",
                    "alert_preview",
                    "notify_managers_last_occurrence",
                    "staff_absent",
                    "physical_access_levels",
                )
            },
        ),
    )

    def alert_preview(self, obj: Closure):
        if obj.alert_template and obj.closuretime_set.exists():
            try:
                alert_style = "width: 350px; color: #a94442; background-color: #f2dede; border-color: #dca7a7;padding: 15px; margin-bottom: 10px; border: 1px solid transparent; border-radius: 4px;"
                display_title = f'<span style="font-weight:bold">{obj.name}</span><br>' if obj.name else ""
                return iframe_content(
                    f'<div style="{alert_style}">{display_title}{linebreaksbr(obj.closuretime_set.first().alert_contents())}</div>',
                    extra_style="padding-bottom: 15%",
                )
            except Exception:
                pass
        return ""

    @admin.display(description="Times")
    def get_times_display(self, closure: Closure) -> str:
        return mark_safe(
            "<br>".join(
                [
                    format_daterange(
                        ct.start_time,
                        ct.end_time,
                        dt_format="SHORT_DATETIME_FORMAT",
                        d_format="SHORT_DATE_FORMAT",
                        date_separator=" ",
                        time_separator=" - ",
                    )
                    for ct in ClosureTime.objects.filter(closure=closure)
                ]
            )
        )


class TemporaryPhysicalAccessAdminForm(forms.ModelForm):
    class Meta:
        model = TemporaryPhysicalAccess
        fields = "__all__"

    class Media:
        js = ("admin/time_options_override.js",)


@register(TemporaryPhysicalAccess)
class TemporaryPhysicalAccessAdmin(admin.ModelAdmin):
    list_select_related = ("user", "physical_access_level__area")
    list_display = ("id", "user", "start_time", "end_time", "get_area_name", "get_schedule_display_with_times")
    list_filter = (
        ("physical_access_level", admin.RelatedOnlyFieldListFilter),
        ("physical_access_level__area", TreeRelatedFieldListFilter),
        "end_time",
        "start_time",
        ("user", admin.RelatedOnlyFieldListFilter),
    )
    form = TemporaryPhysicalAccessAdminForm
    autocomplete_fields = ["user", "physical_access_level"]

    @admin.display(ordering="physical_access_level__area", description="Area")
    def get_area_name(self, tpa: TemporaryPhysicalAccess) -> str:
        return tpa.physical_access_level.area.name

    @admin.display(description="Schedule")
    def get_schedule_display_with_times(self, tpa: TemporaryPhysicalAccess) -> str:
        return tpa.physical_access_level.get_schedule_display_with_times()


@register(TemporaryPhysicalAccessRequest)
class TemporaryPhysicalAccessRequestAdmin(admin.ModelAdmin):
    list_select_related = ("creator", "physical_access_level", "reviewer")
    list_display = (
        "creator",
        "creation_time",
        "other_users_display",
        "start_time",
        "end_time",
        "physical_access_level",
        "status_display",
        "reviewer",
        "deleted",
    )
    list_filter = (
        "status",
        "deleted",
        ("creator", admin.RelatedOnlyFieldListFilter),
        ("physical_access_level", admin.RelatedOnlyFieldListFilter),
    )
    filter_horizontal = ("other_users",)
    actions = [access_requests_export_csv]
    autocomplete_fields = ["creator", "last_updated_by", "reviewer", "physical_access_level"]

    @admin.display(ordering="other_users", description="Buddies")
    def other_users_display(self, access_request: TemporaryPhysicalAccessRequest):
        return mark_safe("<br>".join([u.username for u in access_request.other_users.all()]))

    @admin.display(ordering="status", description="Status")
    def status_display(self, access_request: TemporaryPhysicalAccessRequest):
        return access_request.get_status_display()


@register(ContactInformationCategory)
class ContactInformationCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "display_order")


@register(ContactInformation)
class ContactInformationAdmin(admin.ModelAdmin):
    list_select_related = ("category", "user")
    list_display = ("name", "category", "user", "image_thumbnail")
    autocomplete_fields = ["user"]

    @admin.display(ordering="image", description="Image")
    def image_thumbnail(self, obj):
        if obj.image:
            return mark_safe(f'<img src="{obj.image.url}" height="32px" />')
        return "No image"


@register(LandingPageChoice)
class LandingPageChoiceAdmin(admin.ModelAdmin):
    list_display = (
        "display_order",
        "name",
        "icon_thumbnail",
        "url",
        "get_view_permissions",
        "open_in_new_tab",
        "secure_referral",
        "hide_from_mobile_devices",
        "hide_from_desktop_computers",
    )
    list_display_links = ("name",)

    @admin.display(description="View permissions", ordering="view_permissions")
    def get_view_permissions(self, obj: LandingPageChoice):
        return mark_safe(
            "<br>".join(
                str(obj.get_view_permissions_field().role_display(role_str, admin_display=True))
                for role_str in obj.view_permissions
            )
        )

    @admin.display(ordering="image", description="Icon")
    def icon_thumbnail(self, obj):
        if obj.image:
            return mark_safe(f'<img src="{obj.image.url}" height="32px" />')
        return "No icon"


@register(Customization)
class CustomizationAdmin(admin.ModelAdmin):
    list_display = ("name", "value")
    search_fields = ["name"]


@register(ScheduledOutageCategory)
class ScheduledOutageCategoryAdmin(admin.ModelAdmin):
    list_display = ("name",)


@register(ScheduledOutage)
class ScheduledOutageAdmin(admin.ModelAdmin):
    list_select_related = ("tool", "area", "resource", "creator")
    list_display = ("id", "tool", "area", "resource", "creator", "title", "start", "end")
    list_filter = (
        ("tool", admin.RelatedOnlyFieldListFilter),
        ("area", TreeRelatedFieldListFilter),
        ("resource", admin.RelatedOnlyFieldListFilter),
        ("creator", admin.RelatedOnlyFieldListFilter),
    )
    autocomplete_fields = ["tool", "creator"]
    date_hierarchy = "start"


@register(UnplannedOutage)
class UnplannedOutageAdmin(admin.ModelAdmin):
    list_select_related = ("tool", "resource")
    list_display = ("id", "tool", "resource", "start", "end")
    list_filter = (("tool", admin.RelatedOnlyFieldListFilter), ("resource", admin.RelatedOnlyFieldListFilter))
    autocomplete_fields = ["tool", "resource"]
    date_hierarchy = "start"

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser


@register(News)
class NewsAdmin(admin.ModelAdmin):
    list_display = ("id", "title", "created", "last_updated", "archived", "pinned")
    list_filter = ("archived", "pinned")


@register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_select_related = ("user", "content_type")
    list_display = ("id", "user", "get_item", "notification_type", "expiration")
    list_filter = (
        ("content_type", admin.RelatedOnlyFieldListFilter),
        "notification_type",
    )
    autocomplete_fields = ["user"]

    @admin.display(description="Item")
    def get_item(self, obj: Notification):
        return admin_get_item(obj.content_type, obj.object_id)


@register(BadgeReader)
class BadgeReaderAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "send_key", "record_key")


@register(ToolUsageCounter)
class ToolUsageCounterAdmin(admin.ModelAdmin):
    list_select_related = ("tool", "last_reset_by")
    list_display = (
        "name",
        "tool",
        "tool_post_usage_question",
        "tool_pre_usage_question",
        "value",
        "warning_threshold",
        "default_value",
        "staff_members_can_reset",
        "qualified_users_can_reset",
        "superusers_can_reset",
        "last_reset",
        "last_reset_by",
        "is_active",
    )
    list_filter = (
        ("tool_post_usage_question", admin.EmptyFieldListFilter),
        ("tool_pre_usage_question", admin.EmptyFieldListFilter),
        "staff_members_can_reset",
        "qualified_users_can_reset",
        "superusers_can_reset",
        ("tool", admin.RelatedOnlyFieldListFilter),
        "last_reset",
    )
    readonly_fields = ("warning_threshold_reached",)
    autocomplete_fields = ["tool", "last_reset_by"]


class RequestMessageInlines(GenericStackedInline):
    model = RequestMessage
    extra = 1
    autocomplete_fields = ["author"]


@register(BuddyRequest)
class BuddyRequestAdmin(admin.ModelAdmin):
    list_select_related = ("user", "area")
    inlines = [RequestMessageInlines]
    form = BuddyRequestForm
    list_display = ("user", "start", "end", "area", "reply_count", "expired", "deleted")
    list_filter = (
        "expired",
        "deleted",
        ("user", admin.RelatedOnlyFieldListFilter),
        ("area", TreeRelatedFieldListFilter),
    )
    autocomplete_fields = ["user"]

    @admin.display(ordering="replies", description="Replies")
    def reply_count(self, buddy_request: BuddyRequest):
        return buddy_request.replies.count()


@register(AdjustmentRequest)
class AdjustmentRequestAdmin(admin.ModelAdmin):
    list_select_related = ("creator", "item_type")
    inlines = [RequestMessageInlines]
    list_display = (
        "id",
        "creator",
        "creation_time",
        "last_updated",
        "get_item",
        "get_status_display",
        "reply_count",
        "waive",
        "applied",
        "deleted",
    )
    list_filter = (
        "status",
        "deleted",
        "applied",
        "waive",
        ("creator", admin.RelatedOnlyFieldListFilter),
        ("reviewer", admin.RelatedOnlyFieldListFilter),
    )
    date_hierarchy = "last_updated"
    actions = [adjustment_requests_export_csv, adjustment_requests_mark_as_applied]
    readonly_fields = ["creation_time"]

    @admin.display(ordering="replies", description="Replies")
    def reply_count(self, adjustment_request: AdjustmentRequest):
        return adjustment_request.replies.count()

    @admin.display(description="Item")
    def get_item(self, adjustment_request: AdjustmentRequest):
        return admin_get_item(adjustment_request.item_type, adjustment_request.item_id)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            obj.delete()


@register(StaffAbsenceType)
class StaffAbsenceTypeAdmin(admin.ModelAdmin):
    list_display = ("name", "description")


@register(StaffAvailabilityCategory)
class StaffAvailabilityCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "display_order")


@register(StaffAvailability)
class StaffAvailabilityAdmin(admin.ModelAdmin):
    list_select_related = ("staff_member", "category")
    search_fields = (
        "staff_member__first_name",
        "staff_member__last_name",
        "staff_member__username",
        "staff_member__email",
    )
    list_display = ("staff_member", "category", "visible", "start_time", "end_time", *StaffAvailability.DAYS)
    list_filter = ("category", *StaffAvailability.DAYS)
    autocomplete_fields = ["staff_member"]

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        """We only want active users here"""
        if db_field.name == "staff_member":
            kwargs["queryset"] = User.objects.filter(is_active=True)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


@register(StaffAbsence)
class StaffAbsenceAdmin(admin.ModelAdmin):
    list_select_related = ("staff_member__staff_member", "absence_type")
    list_display = ("creation_time", "staff_member", "absence_type", "full_day", "start_date", "end_date")
    list_filter = (
        ("staff_member", admin.RelatedOnlyFieldListFilter),
        "absence_type",
        "start_date",
        "end_date",
        "creation_time",
    )
    autocomplete_fields = ["staff_member"]


class ChemicalHazardAdminForm(forms.ModelForm):
    class Meta:
        model = ChemicalHazard
        fields = "__all__"

    chemicals = forms.ModelMultipleChoiceField(
        queryset=Chemical.objects.all(),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="Chemicals", is_stacked=False),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        set_reverse_many_to_many_admin_field(self, "chemicals", "chemical_set")

    def clean(self):
        cleaned_data = super().clean()
        logo = cleaned_data.get("logo")

        # only resize if a logo is present and has changed
        if logo and not isinstance(logo, FieldFile):
            from NEMO.utilities import resize_image

            # resize image to 250x250 maximum
            cleaned_data["logo"] = resize_image(logo, 250)


@register(ChemicalHazard)
class ChemicalHazardAdmin(admin.ModelAdmin):
    form = ChemicalHazardAdminForm
    list_display = ("name", "display_order", "logo_thumbnail")

    def save_model(self, request, obj: ChemicalHazard, form, change):
        super().save_model(request, obj, form, change)
        if "chemicals" in form.changed_data:
            obj.chemical_set.set(form.cleaned_data["chemicals"])

    @admin.display(ordering="logo", description="Logo")
    def logo_thumbnail(self, obj):
        if obj.logo:
            return mark_safe(f'<img src="{obj.logo.url}" height="32px" />')
        return "No logo"


@register(Chemical)
class ChemicalAdmin(admin.ModelAdmin):
    filter_horizontal = ("hazards",)
    list_filter = ("hazards",)


@register(SafetyTraining)
class SafetyTrainingAdmin(admin.ModelAdmin):
    list_display = ("name", "display_order")


@register(OnboardingPhase)
class OnboardingPhaseAdmin(admin.ModelAdmin):
    list_display = ("name", "display_order")


class ToolCredentialsAdminForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["authorized_staff"].queryset = User.objects.filter(is_active=True).filter(
            Q(is_staff=True) | Q(staff_for_tools__isnull=False)
        )


@register(ToolCredentials)
class ToolCredentialsAdmin(ModelAdminRedirectMixin, admin.ModelAdmin):
    list_select_related = ("tool",)
    list_display = ["get_tool_category", "tool", "is_tool_visible", "username", "password", "comments"]
    list_filter = [("tool", admin.RelatedOnlyFieldListFilter), "tool__visible"]
    autocomplete_fields = ["tool"]
    filter_horizontal = ["authorized_staff"]
    form = ToolCredentialsAdminForm

    @display(ordering="tool___category", description="Tool category")
    def get_tool_category(self, obj: ToolCredentials) -> str:
        return obj.tool._category

    @admin.display(ordering="tool__visible", description="Tool visibility")
    def is_tool_visible(self, obj: Configuration):
        return obj.tool.get_visible_display()


@register(StaffAssistanceRequest)
class StaffAssistanceRequestAdmin(admin.ModelAdmin):
    list_select_related = ("user",)
    list_display = (
        "user",
        "creation_time",
        "other_users_display",
        "resolved",
        "deleted",
    )
    list_filter = (
        "resolved",
        "deleted",
        ("user", admin.RelatedOnlyFieldListFilter),
    )
    date_hierarchy = "creation_time"
    readonly_fields = ["creation_time"]
    autocomplete_fields = ["user"]

    @admin.display(description="Staff members")
    def other_users_display(self, obj: StaffAssistanceRequest):
        return mark_safe("<br>".join([u.username for u in obj.creator_and_reply_users() if u != obj.user]))


@register(EmailLog)
class EmailLogAdmin(admin.ModelAdmin):
    list_display = ["id", "category", "sender", "to", "subject", "when", "ok"]
    list_filter = ["category", "ok"]
    search_fields = ["subject", "content", "to"]
    readonly_fields = (
        "when",
        "content_preview",
    )
    date_hierarchy = "when"

    def content_preview(self, obj):
        if obj.content:
            return iframe_content(obj.content)
        else:
            return ""

    def has_delete_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class CustomGroupAdminForm(forms.ModelForm):
    users = ModelMultipleChoiceField(
        queryset=User.objects.all(),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="Users", is_stacked=False),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        set_reverse_many_to_many_admin_field(self, "users", "user_set")

    def _save_m2m(self):
        super()._save_m2m()
        exclude = self._meta.exclude
        fields = self._meta.fields
        # Check for fields and exclude
        if fields and "users" not in fields or exclude and "users" in exclude:
            return
        if "users" in self.cleaned_data:
            self.instance.user_set.set(self.cleaned_data["users"])


class CustomGroupAdmin(GroupAdmin):
    form = CustomGroupAdminForm


class PermissionAdminForm(forms.ModelForm):
    users = ModelMultipleChoiceField(
        queryset=User.objects.all(),
        required=False,
        widget=FilteredSelectMultiple(verbose_name="Users", is_stacked=False),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        set_reverse_many_to_many_admin_field(self, "users", "user_set")

    def _save_m2m(self):
        super()._save_m2m()
        exclude = self._meta.exclude
        fields = self._meta.fields
        # Check for fields and exclude
        if fields and "users" not in fields or exclude and "users" in exclude:
            return
        if "users" in self.cleaned_data:
            self.instance.user_set.set(self.cleaned_data["users"])


@admin.register(Permission)
class PermissionAdmin(admin.ModelAdmin):
    search_fields = ("name", "codename")
    form = PermissionAdminForm


@admin.register(LogEntry)
class LogEntryAdmin(admin.ModelAdmin):
    list_select_related = ("user", "content_type")
    list_display = ("id", "user", "action_time", "content_type", "object_id", "object_repr", "action_flag")
    list_filter = [("user", admin.RelatedOnlyFieldListFilter), "action_flag"]

    def __init__(self, model, admin_site):
        model._meta.verbose_name_plural = "Detailed admin history"
        super().__init__(model, admin_site)

    def has_delete_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


def iframe_content(content, extra_style="padding-bottom: 65%") -> str:
    return mark_safe(
        f'<div id="iframe-container" style="position: relative; display: block; overflow: hidden; width:100%; height:100%; {extra_style}"><iframe style="width:100%; height:100%; border:none" src="data:text/html,{urlencode(content)}"></iframe></div><script>django.jQuery("#iframe-container").parent(".readonly").css("flex","1");</script>'
    )


def has_admin_site_permission(request):
    """
    Return True if the given HttpRequest has permission to view
    *at least one* page in the admin site.
    In our case, anyone with a staff permission should be able
    to access the admin site
    """
    user: User = request.user
    return user.is_active and (user.is_superuser or user.get_all_permissions())


# Register our new admin permission
admin.site.has_permission = has_admin_site_permission

# Register other models
admin.site.register(ProjectDiscipline)
admin.site.register(UserType)
admin.site.register(ProjectType)
admin.site.register(AccountType)
admin.site.register(ResourceCategory)
admin.site.unregister(Group)
admin.site.register(Group, CustomGroupAdmin)
