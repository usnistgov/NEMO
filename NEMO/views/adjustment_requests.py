from datetime import timedelta
from typing import List, Set

from django.contrib.auth.decorators import login_required
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ObjectDoesNotExist
from django.db.models import F, Q, QuerySet
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.template.defaultfilters import linebreaksbr
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from NEMO.billing_service import billing_service
from NEMO.decorators import accounting_or_user_office_or_manager_required
from NEMO.forms import AdjustmentRequestForm
from NEMO.mixins import BillableItemMixin
from NEMO.models import (
    AdjustmentRequest,
    Area,
    AreaAccessRecord,
    ConsumableWithdraw,
    Notification,
    RequestMessage,
    RequestStatus,
    Reservation,
    StaffCharge,
    Tool,
    UsageEvent,
    User,
)
from NEMO.utilities import (
    BasicDisplayTable,
    EmailCategory,
    bootstrap_primary_color,
    export_format_datetime,
    get_django_view_name_from_url,
    get_full_url,
    render_email_template,
    send_mail,
    set_default_session_variable,
)
from NEMO.views.customization import AdjustmentRequestsCustomization, EmailsCustomization, get_media_file_contents
from NEMO.views.notifications import (
    create_adjustment_request_notification,
    create_request_message_notification,
    delete_notification,
    get_notifications,
)
from NEMO.views.pagination import SortedPaginator


@login_required
@require_GET
def adjustment_requests(request, status: int):
    user: User = request.user

    if not AdjustmentRequestsCustomization.are_adjustment_requests_enabled_for_user(user):
        return HttpResponseBadRequest("Adjustment requests are not enabled")

    status = status if status in [0, 1, 2] else 0
    request_status = RequestStatus(status)
    prefix = "adjustment_requests_" + request_status.name.lower()
    selected_applied_status = set_default_session_variable(
        request, "applied_status", session_variable_name=prefix + "_applied_status"
    )
    selected_tool_category = set_default_session_variable(
        request, "tool_category", session_variable_name=prefix + "_tool_category"
    )
    selected_area_id = set_default_session_variable(request, "area_id", session_variable_name=prefix + "_area_id")

    adj_requests = AdjustmentRequest.objects.filter(deleted=False, status=request_status)
    if selected_applied_status:
        adj_requests = adj_requests.filter(applied=bool(selected_applied_status == "true"))
    if selected_tool_category:
        adj_requests = adj_requests.filter(
            Q(item_tool___category=selected_tool_category) | Q(item_tool__parent_tool___category=selected_tool_category)
        )
    if selected_area_id:
        adj_requests = adj_requests.filter(item_area_id=selected_area_id)
    adj_requests = adj_requests.select_related("creator", "item_type", "reviewer").prefetch_related(
        "item", "original_project", "new_project", "item_tool", "item_tool__parent_tool", "item_area", "replies"
    )
    my_requests = adj_requests.filter(creator=user)

    user_is_reviewer = user.is_adjustment_request_reviewer
    user_is_staff = user.is_facility_manager or user.is_user_office or user.is_accounting_officer
    if not user_is_reviewer and not user_is_staff:
        # only show own requests
        adj_requests = my_requests
    elif user_is_reviewer:
        # show all requests the user can review, exclude the rest
        adj_requests = for_reviewer(adj_requests, user)

    # Special case here if we have set tool, area or status and no results => reset the parameter so we don't get stuck
    if selected_applied_status or selected_tool_category or selected_area_id:
        if not adj_requests.exists():
            if selected_applied_status:
                del request.session[prefix + "_applied_status"]
                return redirect("adjustment_requests", status=status)
            if selected_tool_category:
                del request.session[prefix + "_tool_category"]
                return redirect("adjustment_requests", status=status)
            if selected_area_id:
                del request.session[prefix + "_area_id"]
                return redirect("adjustment_requests", status=status)

    js_callback = f"load_adjustment_requests_" + request_status.name.lower()

    order_by = "-last_updated" if request_status == RequestStatus.APPROVED else "-creation_time"
    page = SortedPaginator(adj_requests, request, order_by=order_by, js_callback=js_callback).get_current_page()

    request_tool_categories = set(
        AdjustmentRequest.objects.filter(deleted=False, status=request_status).values_list(
            "item_tool___category", flat=True
        )
    )
    request_tool_categories |= set(
        AdjustmentRequest.objects.filter(deleted=False, status=request_status).values_list(
            "item_tool__parent_tool___category", flat=True
        )
    )
    if None in request_tool_categories:
        request_tool_categories.remove(None)
    request_tool_categories = sorted(request_tool_categories, key=lambda x: x.lower())

    dictionary = {
        "page": page,
        "adjustment_requests_description": AdjustmentRequestsCustomization.get("adjustment_requests_description"),
        "request_notifications": get_notifications(request.user, Notification.Types.ADJUSTMENT_REQUEST, delete=False),
        "reply_notifications": get_notifications(request.user, Notification.Types.ADJUSTMENT_REQUEST_REPLY),
        "user_is_reviewer": user_is_reviewer,
        "request_statuses": RequestStatus.choices_without_expired(),
        "selected_status": request_status.value,
        "selected_applied_status": selected_applied_status,
        "selected_tool_category": selected_tool_category,
        "selected_area_id": selected_area_id,
        "request_tool_categories": request_tool_categories,
        "request_areas": set(
            Area.objects.filter(
                id__in=AdjustmentRequest.objects.filter(deleted=False, status=request_status).values_list(
                    "item_area_id", flat=True
                )
            )
        ),
    }

    # Delete notifications for seen requests
    Notification.objects.filter(
        user=request.user, notification_type=Notification.Types.ADJUSTMENT_REQUEST, object_id__in=my_requests
    ).delete()
    return render(request, "requests/adjustment_requests/adjustment_requests.html", dictionary)


def authorized_charge(type_id, object_id, user, original_item):
    try:
        content_type = ContentType.objects.get_for_id(type_id)
        model = content_type.model_class()
        if model is None or not issubclass(model, BillableItemMixin):
            return None
        item = model.objects.get(pk=object_id)
    except (ObjectDoesNotExist, ValueError, TypeError):
        return None
    if item == original_item or item.can_be_adjusted(user):
        return item
    return None


def selectable_projects(user: User, customer: User, charge: BillableItemMixin | None, is_reviewer: bool) -> QuerySet:
    """Returns the projects the given user can select as the new project for this charge"""
    projects = customer.projects.order_by("-active", "name")
    if not charge or user == customer or is_reviewer:
        return projects
    if charge.get_operator() == user and user.is_staff_on_tool(getattr(charge, "tool", None)):
        # staff requesting an adjustment for work they did on behalf of the customer
        return projects
    # project/account managers can only move charges between projects they manage
    managed_projects = billing_service.get_managed_projects(user)
    return projects.filter(id__in=[project.id for project in managed_projects])


def adjustment_request_exists(charge: BillableItemMixin, exclude_id=None) -> bool:
    return (
        AdjustmentRequest.objects.filter(
            deleted=False, item_type=ContentType.objects.get_for_model(charge), item_id=charge.id
        )
        .exclude(id=exclude_id)
        .exists()
    )


@login_required
@require_http_methods(["GET", "POST"])
def create_adjustment_request(request, request_id=None, item_type_id=None, item_id=None):
    user: User = request.user
    if not AdjustmentRequestsCustomization.are_adjustment_requests_enabled_for_user(user):
        return HttpResponseBadRequest("Adjustment requests are not enabled")

    adjustment_request = get_object_or_404(AdjustmentRequest, id=request_id) if request_id else AdjustmentRequest()
    edit = bool(adjustment_request.id)
    if edit and adjustment_request.creator != user and user not in adjustment_request.reviewers():
        return HttpResponseBadRequest("You are not allowed to edit this request.")

    original_item = adjustment_request.item if edit else None
    original_new_project_id = adjustment_request.new_project_id

    if item_type_id:
        item = authorized_charge(item_type_id, item_id, user, original_item)
        if not item:
            return HttpResponseBadRequest("You are not allowed to select this charge.")
        adjustment_request.item = item
    initial_data = {"creator": adjustment_request.creator if edit else user}
    # set those initial properties on the form if we just changed the charge
    item_changed = bool(item_type_id)
    if item_changed and adjustment_request.item and adjustment_request.item.can_times_be_changed():
        initial_data["new_start"] = adjustment_request.item.start
        initial_data["new_end"] = adjustment_request.item.end
    if item_changed and adjustment_request.item and adjustment_request.item.can_quantity_be_changed():
        initial_data["new_quantity"] = adjustment_request.item.quantity
    if item_changed and adjustment_request.item:
        initial_data["new_project"] = adjustment_request.item.project
    description = request.GET.get("description")
    if description:
        initial_data["description"] = description

    form = AdjustmentRequestForm(
        request.POST or None,
        instance=adjustment_request,
        initial=initial_data,
    )

    item_type = form.data.get("item_type") if form.is_bound else None
    item_id = form.data.get("item_id") if form.is_bound else None

    # charge from the form always has priority
    charge: BillableItemMixin = adjustment_request.item
    if item_type and item_id:
        charge = authorized_charge(item_type, item_id, user, original_item)
        if not charge:
            return HttpResponseBadRequest("You are not allowed to select this charge.")

    # Find the customer:
    # 1. We have a charge, the customer is the customer of the charge
    # 2. We have an adjustment request, the customer is the creator of the adjustment request (if we have a creator)
    # 3. Otherwise, the person making the request is the customer
    customer = user
    if charge:
        customer = charge.get_customer()
    elif adjustment_request and adjustment_request.creator_id:
        customer = adjustment_request.creator
    is_reviewer = edit and user in adjustment_request.reviewers()
    customer_projects = selectable_projects(user, customer, charge, is_reviewer)
    dictionary = {"item": charge, "form": form, "customer_projects": customer_projects}
    if get_django_view_name_from_url(request.META.get("HTTP_REFERER", "")) == "create_adjustment_request":
        dictionary["select_not_required"] = True
    if not edit:
        dictionary["eligible_items"] = adjustment_eligible_items(user, current_item=charge)

    if request.method == "POST":
        # some extra validation needs to be done here because it depends on the user
        errors = []
        if edit:
            if adjustment_request.deleted:
                errors.append("You are not allowed to edit deleted requests.")
            if adjustment_request.status != RequestStatus.PENDING:
                errors.append("Only pending requests can be modified.")
        if charge and charge != original_item and adjustment_request_exists(charge, adjustment_request.id):
            errors.append("An adjustment request already exists for this charge.")

        # add errors to the form for better display
        for error in errors:
            form.add_error(None, error)

        # the form already removed the new project if it's the same as the charge's project
        new_project = form.cleaned_data.get("new_project") if form.is_valid() else None
        if (
            new_project
            and new_project.id != original_new_project_id
            and not customer_projects.filter(id=new_project.id).exists()
        ):
            form.add_error("new_project", "You are not allowed to select this project.")

        if form.is_valid():
            adjust_charge = False
            if not edit:
                form.instance.creator = user
            if edit and user in adjustment_request.reviewers():
                decision = [
                    state
                    for state in ["approve_request", "approve_apply_request", "deny_request"]
                    if state in request.POST
                ]
                if decision:
                    actual_decision = next(iter(decision))
                    if actual_decision.startswith("approve_"):
                        adjustment_request.status = RequestStatus.APPROVED
                        if actual_decision == "approve_apply_request" and AdjustmentRequestsCustomization.get_bool(
                            "adjustment_requests_apply_button"
                        ):
                            adjust_charge = True
                    else:
                        adjustment_request.status = RequestStatus.DENIED
                    adjustment_request.reviewer = user

            form.instance.last_updated_by = user
            new_adjustment_request = form.save()

            # We only apply it here in case something goes wrong when saving it
            if adjust_charge:
                new_adjustment_request.apply_adjustment(user)

            reviewers: Set[User] = set(list(adjustment_request.reviewers()))

            create_adjustment_request_notification(new_adjustment_request)
            if edit:
                # remove notification for current user and other reviewers
                delete_notification(Notification.Types.ADJUSTMENT_REQUEST, adjustment_request.id, [user])
                if user in reviewers:
                    delete_notification(Notification.Types.ADJUSTMENT_REQUEST, adjustment_request.id, reviewers)
            send_request_received_email(request, new_adjustment_request, edit, reviewers)
            return redirect("user_requests", "adjustment")
    return render(request, "requests/adjustment_requests/adjustment_request.html", dictionary)


@login_required
@require_POST
def adjustment_request_reply(request, request_id):
    user: User = request.user
    if not AdjustmentRequestsCustomization.are_adjustment_requests_enabled_for_user(user):
        return HttpResponseBadRequest("Adjustment requests are not enabled")

    adjustment_request = get_object_or_404(AdjustmentRequest, id=request_id)
    message_content = request.POST["reply_content"]
    expiration = timezone.now() + timedelta(days=30)  # 30 days for adjustment requests replies to expire

    if adjustment_request.status != RequestStatus.PENDING:
        return HttpResponseBadRequest("Replies are only allowed on PENDING requests")
    elif user != adjustment_request.creator and user not in adjustment_request.reviewers():
        return HttpResponseBadRequest("Only the creator and reviewers can reply to adjustment requests")
    elif message_content:
        reply = RequestMessage()
        reply.content_object = adjustment_request
        reply.content = message_content
        reply.author = user
        reply.save()
        create_request_message_notification(reply, Notification.Types.ADJUSTMENT_REQUEST_REPLY, expiration)
        email_interested_parties(
            reply, get_full_url(f"{reverse('user_requests', kwargs={'tab': 'adjustment'})}?#{reply.id}", request)
        )
    return redirect("user_requests", "adjustment")


@login_required
@require_GET
def delete_adjustment_request(request, request_id):
    if not AdjustmentRequestsCustomization.are_adjustment_requests_enabled_for_user(request.user):
        return HttpResponseBadRequest("Adjustment requests are not enabled")

    adjustment_request = get_object_or_404(AdjustmentRequest, id=request_id)

    if adjustment_request.creator != request.user:
        return HttpResponseBadRequest("You are not allowed to delete a request you didn't create.")
    if adjustment_request.status != RequestStatus.PENDING:
        return HttpResponseBadRequest("You are not allowed to delete a request that was already completed.")

    adjustment_request.deleted = True
    adjustment_request.save(update_fields=["deleted"])
    delete_notification(Notification.Types.ADJUSTMENT_REQUEST, adjustment_request.id)
    return redirect("user_requests", "adjustment")


@login_required
@require_GET
def mark_adjustment_as_applied(request, request_id):
    user: User = request.user
    if not AdjustmentRequestsCustomization.are_adjustment_requests_enabled_for_user(user):
        return HttpResponseBadRequest("Adjustment requests are not enabled")

    adjustment_request = get_object_or_404(AdjustmentRequest, id=request_id)

    if not user.is_user_office and user not in adjustment_request.reviewers():
        return HttpResponseBadRequest("You are not allowed to mark an adjustment as applied unless you are a reviewer.")
    if adjustment_request.status != RequestStatus.APPROVED:
        return HttpResponseBadRequest(
            "You cannot mark a adjustment as applied unless the request has been approved first"
        )

    adjustment_request.applied = True
    adjustment_request.applied_by = request.user
    adjustment_request.save(update_fields=["applied", "applied_by"])
    return HttpResponse()


@login_required
@require_GET
def apply_adjustment(request, request_id):
    if not AdjustmentRequestsCustomization.are_adjustment_requests_enabled_for_user(request.user):
        return HttpResponseBadRequest("Adjustment requests are not enabled")
    if not AdjustmentRequestsCustomization.get_bool("adjustment_requests_apply_button"):
        return HttpResponseBadRequest("Applying adjustments is not allowed")

    adjustment_request = get_object_or_404(AdjustmentRequest, id=request_id)

    if request.user not in adjustment_request.reviewers():
        return HttpResponseBadRequest("You are not allowed to adjust the charge unless you are a reviewer.")
    if adjustment_request.status != RequestStatus.APPROVED:
        return HttpResponseBadRequest("You cannot apply a adjustment unless the request has been approved first")

    adjustment_request.apply_adjustment(request.user)
    return HttpResponse()


def send_request_received_email(request, adjustment_request: AdjustmentRequest, edit, reviewers: Set[User]):
    user_office_email = EmailsCustomization.get("user_office_email_address")
    adjustment_request_notification_email = get_media_file_contents("adjustment_request_notification_email.html")
    if user_office_email and adjustment_request_notification_email:
        # reviewers
        reviewer_emails = [
            email
            for user in reviewers
            for email in user.get_emails(user.get_preferences().email_send_adjustment_request_updates)
        ]
        status = (
            "approved"
            if adjustment_request.status == RequestStatus.APPROVED
            else "denied" if adjustment_request.status == RequestStatus.DENIED else "updated" if edit else "received"
        )
        absolute_url = get_full_url(reverse("user_requests", kwargs={"tab": "adjustment"}), request)
        color_type = "success" if status == "approved" else "danger" if status == "denied" else "info"
        dictionary = {
            "template_color": bootstrap_primary_color(color_type),
            "adjustment_request": adjustment_request,
            "status": status,
            "adjustment_request_url": absolute_url,
            "manager_note": adjustment_request.manager_note if status == "denied" else None,
            "user_office": False,
        }
        message = render_email_template(adjustment_request_notification_email, dictionary)
        cc = None
        enabled_for_creator = AdjustmentRequestsCustomization.are_adjustment_requests_enabled_for_user(
            adjustment_request.creator
        )
        creator_notification = adjustment_request.creator.get_preferences().email_send_adjustment_request_updates
        if enabled_for_creator:
            cc = adjustment_request.creator.get_emails(creator_notification)
        if status in ["received", "updated"]:
            send_mail(
                subject=f"Adjustment request {status}",
                content=message,
                from_email=adjustment_request.creator.email,
                to=reviewer_emails,
                cc=cc,
                email_category=EmailCategory.ADJUSTMENT_REQUESTS,
            )
        else:
            to = reviewer_emails
            cc = None
            if enabled_for_creator:
                to = adjustment_request.creator.get_emails(creator_notification)
                cc = reviewer_emails
            send_mail(
                subject=f"Your adjustment request has been {status}",
                content=message,
                from_email=adjustment_request.reviewer.email,
                to=to,
                cc=cc,
                email_category=EmailCategory.ADJUSTMENT_REQUESTS,
            )

        # Send separate email to the user office (with the extra note) when a request is approved
        # Unless it's also been applied in which case there is nothing to do so no need to notify them
        if not adjustment_request.applied and adjustment_request.status == RequestStatus.APPROVED:
            dictionary["manager_note"] = adjustment_request.manager_note
            dictionary["user_office"] = True
            message = render_email_template(adjustment_request_notification_email, dictionary)
            send_mail(
                subject=f"{adjustment_request.creator.get_name()}'s adjustment request has been {status}",
                content=message,
                from_email=adjustment_request.reviewer.email,
                to=[user_office_email],
                cc=reviewer_emails,
                email_category=EmailCategory.ADJUSTMENT_REQUESTS,
            )


def email_interested_parties(reply: RequestMessage, reply_url):
    creator: User = reply.content_object.creator
    enabled_for_creator = AdjustmentRequestsCustomization.are_adjustment_requests_enabled_for_user(creator)
    for user in reply.content_object.creator_and_reply_users():
        if user != creator or enabled_for_creator:
            if user != reply.author and (user == creator or user.get_preferences().email_new_adjustment_request_reply):
                creator_display = f"{creator.get_name()}'s" if creator != user else "your"
                creator_display_their = creator_display if creator != reply.author else "their"
                subject = f"New reply on {creator_display} adjustment request"
                message = f"""{reply.author.get_name()} also replied to {creator_display_their} adjustment request:
<br><br>
{linebreaksbr(reply.content)}
<br><br>
Please visit {reply_url} to reply"""
                email_notification = user.get_preferences().email_send_adjustment_request_updates
                user.email_user(
                    subject=subject,
                    message=message,
                    from_email=reply.author.email,
                    email_notification=email_notification,
                    email_category=EmailCategory.ADJUSTMENT_REQUESTS,
                )


def adjustment_eligible_items(user: User, current_item=None) -> List[BillableItemMixin]:
    item_number = AdjustmentRequestsCustomization.get_int("adjustment_requests_charges_display_number")
    date_limit = AdjustmentRequestsCustomization.get_date_limit()
    end_filter = {"end__gte": date_limit} if date_limit else {}
    items: List[BillableItemMixin] = []
    if AdjustmentRequestsCustomization.get_bool("adjustment_requests_missed_reservation_enabled"):
        items.extend(
            Reservation.objects.filter(user=user, missed=True).filter(**end_filter).order_by("-end")[:item_number]
        )
    if AdjustmentRequestsCustomization.get_bool("adjustment_requests_tool_usage_enabled"):
        # also add non-remote work on behalf of user
        items.extend(
            UsageEvent.objects.filter(end__isnull=False)
            .filter(Q(user=user, operator=user) | Q(user=user, remote_work=False))
            .filter(**end_filter)
            .order_by("-end")[:item_number]
        )
    if AdjustmentRequestsCustomization.get_bool("adjustment_requests_area_access_enabled"):
        items.extend(
            AreaAccessRecord.objects.filter(customer=user, end__isnull=False, staff_charge__isnull=True)
            .filter(**end_filter)
            .order_by("-end")[:item_number]
        )
    if AdjustmentRequestsCustomization.get_bool("adjustment_requests_consumable_withdrawal_enabled"):
        date_filter = {"date__gte": date_limit} if date_limit else {}
        consumable_withdrawals = (
            ConsumableWithdraw.objects.filter(customer=user).filter(**date_filter).order_by("-date")
        )
        self_checkout = AdjustmentRequestsCustomization.get_bool(
            "adjustment_requests_consumable_withdrawal_self_checkout"
        )
        staff_checkout = AdjustmentRequestsCustomization.get_bool(
            "adjustment_requests_consumable_withdrawal_staff_checkout"
        )
        usage_event = AdjustmentRequestsCustomization.get_bool("adjustment_requests_consumable_withdrawal_usage_event")
        type_filter = Q()
        if not self_checkout:
            type_filter = type_filter & ~Q(
                consumable__allow_self_checkout=True, merchant=F("customer"), usage_event__isnull=True
            )
        if not staff_checkout:
            type_filter = type_filter & (
                Q(usage_event__isnull=False) | Q(merchant__is_staff=False) | Q(merchant=F("customer"))
            )
        if not usage_event:
            type_filter = type_filter & ~Q(usage_event__isnull=False)
        consumable_withdrawals = consumable_withdrawals.filter(type_filter)
        items.extend(consumable_withdrawals[:item_number])
    if AdjustmentRequestsCustomization.get_bool("adjustment_requests_staff_staff_charges_enabled"):
        # Add all charges where staff is the operator and remove the ones where the user is the operator
        items.extend(
            UsageEvent.objects.filter(operator=user, end__isnull=False)
            .exclude(user=F("operator"))
            .filter(**end_filter)
            .order_by("-end")[:item_number]
        )
        items.extend(
            AreaAccessRecord.objects.filter(end__isnull=False, staff_charge__staff_member=user)
            .filter(**end_filter)
            .order_by("-end")[:item_number]
        )
        items.extend(
            StaffCharge.objects.filter(end__isnull=False, staff_member=user)
            .filter(**end_filter)
            .order_by("-end")[:item_number]
        )
    if current_item and current_item in items:
        items.remove(current_item)
    # Remove already adjusted charges. filter by id first
    for previously_adjusted in AdjustmentRequest.objects.filter(deleted=False, item_id__in=[item.id for item in items]):
        # Then confirm it's the correct item
        if previously_adjusted.item in items:
            items.remove(previously_adjusted.item)
    items.sort(key=lambda x: (x.get_end(), x.get_start()), reverse=True)
    return items[:item_number]


@accounting_or_user_office_or_manager_required
@require_GET
def csv_export(request):
    return adjustments_csv_export(AdjustmentRequest.objects.filter(deleted=False))


def adjustments_csv_export(request_list: List[AdjustmentRequest]) -> HttpResponse:
    table_result = BasicDisplayTable()
    table_result.add_header(("status", "Status"))
    table_result.add_header(("created_date", "Created date"))
    table_result.add_header(("last_updated", "Last updated"))
    table_result.add_header(("creator", "Creator"))
    table_result.add_header(("item", "Item"))
    table_result.add_header(("tool", "tool"))
    table_result.add_header(("area", "area"))
    table_result.add_header(("original_start", "Original start"))
    table_result.add_header(("original_end", "Original end"))
    table_result.add_header(("original_quantity", "Original quantity"))
    table_result.add_header(("original_project", "Original project"))
    table_result.add_header(("new_start", "New start"))
    table_result.add_header(("new_end", "New end"))
    table_result.add_header(("new_quantity", "New quantity"))
    table_result.add_header(("new_project", "New project"))
    table_result.add_header(("waived", "Waive requested"))
    table_result.add_header(("reviewer", "Reviewer"))
    table_result.add_header(("applied", "Applied"))
    table_result.add_header(("applied_by", "Applied by"))
    for req in request_list:
        table_result.add_row(
            {
                "status": req.get_status_display(),
                "created_date": req.creation_time,
                "last_updated": req.last_updated,
                "creator": req.creator,
                "item": req.item.get_display() if req.item else "",
                "tool": req.item_tool,
                "area": req.item_area,
                "original_start": req.original_start,
                "original_end": req.original_end,
                "original_quantity": req.original_quantity,
                "original_project": req.original_project,
                "new_start": req.new_start,
                "new_end": req.new_end,
                "new_quantity": req.new_quantity,
                "new_project": req.new_project,
                "waived": req.waive,
                "reviewer": req.reviewer,
                "applied": req.applied,
                "applied_by": req.applied_by,
            }
        )

    filename = f"adjustment_requests_{export_format_datetime()}.csv"
    response = table_result.to_csv()
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def for_reviewer(adjustment_request_qs: QuerySet[AdjustmentRequest], user: User) -> QuerySet[AdjustmentRequest]:
    # Start with the base conditions: the user is an explicit reviewer, or he created the adjustment request
    tools_user_can_review = Tool.objects.filter(_adjustment_request_reviewers=user).values("id")
    can_review_tool = Q(item_tool_id__in=tools_user_can_review) | Q(item_tool__parent_tool_id__in=tools_user_can_review)
    can_review_area = Q(item_area_id__in=Area.objects.filter(adjustment_request_reviewers=user).values("id"))
    created_request = Q(creator=user)

    # If the user is a facility manager, add the new condition.
    if user.is_facility_manager:
        # Condition for tool/area with an empty reviewer list.
        tools_with_reviewers = Tool.objects.filter(_adjustment_request_reviewers__isnull=False).values("id")
        tool_has_no_reviewers = ~Q(item_tool_id__in=tools_with_reviewers) & ~Q(
            item_tool__parent_tool_id__in=tools_with_reviewers
        )
        area_has_no_reviewers = ~Q(
            item_area_id__in=Area.objects.filter(adjustment_request_reviewers__isnull=False).values("id")
        )

        # Now, the logic is: "user is a reviewer OR tool has no reviewers".
        can_review_tool |= tool_has_no_reviewers
        can_review_area |= area_has_no_reviewers

    final_query = created_request | can_review_tool | can_review_area

    return adjustment_request_qs.select_related("item_tool", "item_area").filter(final_query).distinct()
