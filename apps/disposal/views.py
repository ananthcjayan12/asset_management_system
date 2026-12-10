from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from apps.assets.models import Asset
from apps.core.services import audit
from apps.movements.models import AssetMovement
from .forms import DisposalForm, DisposeItemsForm
from .models import DisposalRecord
from .services import available_for_disposal, dispose_items

CART_KEY = "disposal_cart"


def get_cart(request):
    return [int(pk) for pk in request.session.get(CART_KEY, []) if str(pk).isdigit()]


def save_cart(request, ids):
    request.session[CART_KEY] = sorted(set(ids))


def back_to_list(request):
    target = request.POST.get("next", "")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(target)
    return redirect(f"{reverse('disposal:list')}?tab=disposal")


def lot_summary(available):
    """How many items each lot has available for disposal."""
    rows = available.order_by().values("lot").annotate(total=Count("pk", distinct=True)).order_by("lot")
    return [(row["lot"] or "Not yet in a lot", row["total"]) for row in rows]


@login_required
@permission_required("disposal.view_disposalrecord", raise_exception=True)
def disposal_list(request):
    user = request.user
    employee = getattr(user, "employee", None)
    scoped = not (user.has_perm("disposal.classify_lot") or user.has_perm("disposal.approve_disposalrecord")
                  or user.groups.filter(name__in=["Auditor", "Report Viewer", "Director"]).exists())
    tab = request.GET.get("tab", "returns" if scoped else "disposal")
    if tab != "returns":
        tab = "disposal"
    records = DisposalRecord.objects.select_related("asset")
    returns = AssetMovement.objects.filter(movement_type=AssetMovement.Type.RETURN).select_related(
        "asset", "from_employee", "from_division", "to_location", "asset__disposal_record",
    )
    available = available_for_disposal()
    if scoped:
        scope = Q(initiated_by=user)
        if employee:
            scope |= Q(from_employee=employee)
        returns = returns.filter(scope)
        completed_assets = returns.filter(workflow_status=AssetMovement.WorkflowStatus.COMPLETED).values("asset_id")
        records = records.filter(asset_id__in=completed_assets)
        available = available.filter(pk__in=completed_assets)
    cart = get_cart(request)
    context = {"tab": tab, "scoped": scoped, "cart_count": len(cart)}
    if tab == "returns":
        clause = request.GET.get("clause", "")
        category = request.GET.get("category", "")
        if clause:
            returns = returns.filter(return_clause=clause)
        counts = {
            row["material_category"]: row["total"]
            for row in returns.order_by().values("material_category").annotate(total=Count("pk"))
        }
        if category:
            returns = returns.filter(material_category=category)
        context.update({
            "returns": returns, "clause": clause, "category": category,
            "clauses": AssetMovement.ReturnClause.choices,
            "categories": AssetMovement.MaterialCategory.choices,
            "category_counts": [(label, counts.get(value, 0)) for value, label in AssetMovement.MaterialCategory.choices],
            "lot_summary": lot_summary(available),
        })
    else:
        lots = sorted({lot for lot in available.values_list("lot", flat=True)})
        lot = request.GET.get("lot", "")
        category = request.GET.get("category", "")
        q = request.GET.get("q", "").strip()
        if lot:
            available = available.filter(lot="" if lot == "-" else lot)
        if category:
            available = available.filter(category=category)
        if q:
            available = available.filter(Q(brief_description__icontains=q) | Q(nc_no__icontains=q)
                                         | Q(transaction_id__icontains=q) | Q(asset_code__icontains=q))
        context.update({
            "records": records.exclude(status__in=[DisposalRecord.Status.PROPOSED, DisposalRecord.Status.APPROVED])
            if not scoped else records,
            "available": None if scoped else available, "cart_ids": set(cart),
            "lots": lots, "lot": lot, "category": category, "q": q,
            "categories": AssetMovement.MaterialCategory.choices,
            "list_url": request.get_full_path(),
        })
    return render(request, "disposal/disposal_list.html", context)


@login_required
@permission_required("disposal.dispose_items", raise_exception=True)
@require_POST
def cart_add(request):
    chosen = [int(pk) for pk in request.POST.getlist("asset") if pk.isdigit()]
    allowed = set(available_for_disposal().filter(pk__in=chosen).values_list("pk", flat=True))
    cart = set(get_cart(request))
    added = allowed - cart
    save_cart(request, cart | allowed)
    if added:
        messages.success(request, f"Added {len(added)} item{'s' if len(added) != 1 else ''} to the disposal cart.")
    else:
        messages.info(request, "Tick the items to add, or they are already in the cart.")
    return back_to_list(request)


@login_required
@permission_required("disposal.dispose_items", raise_exception=True)
@require_POST
def cart_remove(request, asset_id):
    save_cart(request, [pk for pk in get_cart(request) if pk != asset_id])
    return redirect("disposal:cart")


@login_required
@permission_required("disposal.dispose_items", raise_exception=True)
@require_POST
def cart_clear(request):
    save_cart(request, [])
    messages.info(request, "The disposal cart is empty.")
    return redirect(f"{reverse('disposal:list')}?tab=disposal")


@login_required
@permission_required("disposal.dispose_items", raise_exception=True)
def cart(request):
    ids = get_cart(request)
    items = available_for_disposal().filter(pk__in=ids)
    item_ids = list(items.values_list("pk", flat=True))
    if len(item_ids) != len(ids):  # Something was sold or moved meanwhile; keep the cart honest.
        save_cart(request, item_ids)
        if request.method == "GET":
            messages.warning(request, "Items that are no longer available were removed from the cart.")
    lots = {item.lot for item in items}
    form = DisposeItemsForm(request.POST or None, initial={"lot_name": lots.pop() if len(lots) == 1 else ""})
    if request.method == "POST" and item_ids and form.is_valid():
        try:
            records = dispose_items(asset_ids=item_ids, user=request.user,
                                    outcome=form.cleaned_data["outcome"], **form.details())
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            save_cart(request, [])
            messages.success(request, f"{len(records)} item{'s' if len(records) != 1 else ''} {records[0].get_status_display().lower()} in lot {records[0].lot_name}.")
            return redirect(f"{reverse('disposal:list')}?tab=disposal")
    return render(request, "disposal/cart.html", {
        "items": items, "form": form,
        "book_total": items.aggregate(total=Sum("procurement__amount"))["total"],
        "sections": DisposeItemsForm.SECTIONS,
    })


@login_required
@permission_required("disposal.add_disposalrecord", raise_exception=True)
@transaction.atomic
def disposal_create(request):
    asset_id = request.GET.get("asset")
    initial = {"asset": asset_id} if asset_id else {}
    form = DisposalForm(request.POST or None, initial=initial, user=request.user)
    # New records always start as Proposed. Approval/final status is a separate authority.
    form.fields.pop("status", None)
    if request.method == "POST" and form.is_valid():
        record = form.save(commit=False)
        record.status = DisposalRecord.Status.PROPOSED
        record.approved_by = None
        record.save()
        record.asset.current_status = Asset.Status.UNDER_DISPOSAL
        record.asset.save(update_fields=["current_status", "updated_at"])
        audit(actor=request.user, action="DISPOSAL_CREATE", obj=record, description=f"Created disposal record for {record.asset.display_code}")
        messages.success(request, "Disposal record created as Proposed.")
        return redirect("disposal:list")
    return render(request, "shared/form.html", {"form": form, "title": "Disposal, auction, write-off and passout", "submit_label": "Save"})

@login_required
@permission_required("disposal.change_disposalrecord", raise_exception=True)
@transaction.atomic
def disposal_update(request, pk):
    record = get_object_or_404(DisposalRecord.objects.select_for_update().select_related("asset"), pk=pk)
    previous_status = record.status
    form = DisposalForm(request.POST or None, instance=record, user=request.user)
    if request.method == "POST" and form.is_valid():
        requested_status = form.cleaned_data["status"]
        status_changed = requested_status != previous_status
        if status_changed and not request.user.has_perm("disposal.approve_disposalrecord"):
            form.add_error("status", "You do not have permission to approve or change the disposal status.")
        else:
            record = form.save(commit=False)
            if status_changed:
                record.approved_by = request.user
            record.save()
            mapping = {
                DisposalRecord.Status.PROPOSED: Asset.Status.UNDER_DISPOSAL,
                DisposalRecord.Status.APPROVED: Asset.Status.UNDER_DISPOSAL,
                DisposalRecord.Status.AUCTIONED: Asset.Status.DISPOSED,
                DisposalRecord.Status.WRITTEN_OFF: Asset.Status.WRITTEN_OFF,
                DisposalRecord.Status.PASSED_OUT: Asset.Status.PASSED_OUT,
            }
            record.asset.current_status = mapping[record.status]
            record.asset.save(update_fields=["current_status", "updated_at"])
            audit(actor=request.user, action="DISPOSAL_UPDATE", obj=record, description=f"Updated disposal record for {record.asset.display_code}; status={record.status}")
            messages.success(request, "Disposal record updated.")
            return redirect("disposal:list")
    return render(request, "shared/form.html", {"form": form, "title": f"Update disposal - {record.asset.display_code}", "submit_label": "Save changes"})
