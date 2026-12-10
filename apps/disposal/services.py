from decimal import ROUND_DOWN, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce

from apps.assets.models import Asset
from apps.core.services import audit
from apps.movements.models import AssetMovement
from .models import DisposalRecord

OPEN_RECORD_STATUSES = [DisposalRecord.Status.PROPOSED, DisposalRecord.Status.APPROVED]
OUTCOME_ASSET_STATUS = {
    DisposalRecord.Status.AUCTIONED: Asset.Status.DISPOSED,
    DisposalRecord.Status.WRITTEN_OFF: Asset.Status.WRITTEN_OFF,
    DisposalRecord.Status.PASSED_OUT: Asset.Status.PASSED_OUT,
}


def available_for_disposal():
    """Items in stores that came back through a Stores return (or have an open disposal
    record) and are not yet sold, written off or passed out, nor in another workflow."""
    completed_returns = AssetMovement.objects.filter(
        movement_type=AssetMovement.Type.RETURN, workflow_status=AssetMovement.WorkflowStatus.COMPLETED,
    )
    in_workflow = AssetMovement.objects.exclude(
        workflow_status__in=[AssetMovement.WorkflowStatus.COMPLETED, AssetMovement.WorkflowStatus.REJECTED],
    )
    latest_return = completed_returns.filter(asset=OuterRef("pk")).order_by("-movement_date", "-created_at")
    return (
        Asset.objects.filter(is_active=True, current_status__in=[Asset.Status.IN_STOCK, Asset.Status.UNDER_DISPOSAL])
        .filter(Q(pk__in=completed_returns.values("asset_id"))
                | Q(pk__in=DisposalRecord.objects.filter(status__in=OPEN_RECORD_STATUSES).values("asset_id")))
        .exclude(pk__in=in_workflow.values("asset_id"))
        .exclude(disposal_record__status__in=list(OUTCOME_ASSET_STATUS))
        .annotate(
            lot=Coalesce(F("disposal_record__lot_name"), Value("")),
            category=Subquery(latest_return.values("material_category")[:1]),
            clause=Subquery(latest_return.values("return_clause")[:1]),
            returned_on=Subquery(latest_return.values("movement_date")[:1]),
            returned_by=Subquery(latest_return.values("return_from_name")[:1]),
            book_value=F("procurement__amount"),
        )
        .select_related("disposal_record")
        .order_by("lot", "sl_no", "pk")
    )


def split_amount(total, count):
    """Share a lot's sale value over its items; the last item takes the rounding remainder."""
    if total is None or not count:
        return [None] * count
    share = (Decimal(total) / count).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    return [share] * (count - 1) + [Decimal(total) - share * (count - 1)]


@transaction.atomic
def dispose_items(*, asset_ids, user, outcome, **details):
    """Sell (auction), write off or pass out the chosen items in one go."""
    if outcome not in OUTCOME_ASSET_STATUS:
        raise ValidationError("Choose how the items are disposed of.")
    assets = list(Asset.objects.select_for_update().filter(pk__in=asset_ids).order_by("pk"))
    available = set(available_for_disposal().filter(pk__in=asset_ids).values_list("pk", flat=True))
    if not assets or len(assets) != len(set(asset_ids)) or available != {asset.pk for asset in assets}:
        raise ValidationError("Some items are no longer available for disposal. Review the cart and try again.")
    total = details.pop("realized_sale_value", None)
    records = []
    for asset, share in zip(assets, split_amount(total, len(assets))):
        record, _ = DisposalRecord.objects.select_for_update().get_or_create(asset=asset)
        for field, value in details.items():
            setattr(record, field, value)
        record.status = outcome
        record.realized_sale_value = total
        record.apportioned_sale_value = share
        record.approved_by = user
        record.save()
        asset.current_status = OUTCOME_ASSET_STATUS[outcome]
        asset.save(update_fields=["current_status", "updated_at"])
        audit(actor=user, action="DISPOSAL_CART", obj=record,
              description=f"{record.get_status_display()} {asset.display_code} in {record.lot_name or 'no lot'}")
        records.append(record)
    return records
