from django import forms
from django.contrib.auth import get_user_model
from django.urls import reverse_lazy
from django.utils import timezone
from apps.assets.access import employee_assets
from apps.assets.models import Asset
from apps.core.models import Division, Employee, Location
from apps.core.widgets import AppDateInput, SearchableSelect
from .models import AssetMovement
from .services import default_lot_name

DA_GROUP = "Asset Administrator"


def asset_picker():
    """Searchable asset drop-down that loads the asset's details (and fills the form) when chosen."""
    return SearchableSelect(attrs={"hx-get": reverse_lazy("movements:asset_details"), "hx-trigger": "change, load", "hx-target": "#asset-summary"})


class DivisionSourceSelect(SearchableSelect):
    """Searchable select whose options carry their division, so choosing one fills the division field."""

    def __init__(self, priority, attrs=None):
        super().__init__(attrs={"data-division-source": str(priority), **(attrs or {})})

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        division_id = getattr(getattr(value, "instance", None), "division_id", None)
        if division_id:
            option["attrs"]["data-division"] = division_id
        return option


def user_label(user):
    employee = getattr(user, "employee", None)
    name = getattr(employee, "name", "") or user.get_full_name()
    return f"{name} ({user.username})" if name else user.username


class UserChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return user_label(obj)


def dealing_assistants():
    return get_user_model().objects.filter(is_active=True, groups__name=DA_GROUP).select_related("employee").distinct().order_by("username")


class MovementRequestForm(forms.Form):
    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None and not (user.is_superuser or user.groups.filter(name__in=[
            "System Administrator", "Asset Administrator", "Stores Officer",
        ]).exists()):
            asset_field = self.fields["asset"]
            asset_field.queryset = employee_assets(asset_field.queryset, getattr(user, "employee", None))
            self.fields.pop("returned_by", None)
            self.fields.pop("return_from_division", None)


class TransferForm(MovementRequestForm):
    asset = forms.ModelChoiceField(queryset=Asset.objects.filter(is_active=True), widget=asset_picker())
    include_accessories = forms.BooleanField(required=False, initial=True, label="Also transfer the accessories attached to this item")
    destination = forms.ModelChoiceField(queryset=Location.objects.filter(is_active=True), widget=DivisionSourceSelect(priority=1), help_text="Choose the new place / building / room.")
    recipient = forms.ModelChoiceField(queryset=Employee.objects.filter(is_active=True), required=False, widget=DivisionSourceSelect(priority=2), label="Transfer to (name)")
    division = forms.ModelChoiceField(queryset=Division.objects.all(), required=False, label="New division", widget=forms.Select(attrs={"data-division-target": ""}), help_text="Filled from the recipient or destination; change it only if needed.")
    inventory_type = forms.ChoiceField(choices=[("", "Keep current")] + list(Asset.InventoryType.choices), required=False, label="Change PIR/DIR")
    voucher_number = forms.CharField(max_length=100, required=False, label="Transfer voucher no.")
    movement_date = forms.DateField(initial=timezone.localdate, widget=AppDateInput(), label="Transferred date")
    remarks = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))

    def clean(self):
        data = super().clean()
        recipient, division = data.get("recipient"), data.get("division")
        if recipient and division and recipient.division_id and recipient.division_id != division.pk:
            self.add_error("division", "Choose the receiving employee’s division.")
        return data


class ReturnForm(MovementRequestForm):
    asset = forms.ModelChoiceField(queryset=Asset.objects.filter(is_active=True), widget=asset_picker())
    include_accessories = forms.BooleanField(required=False, initial=True, label="Also return the accessories attached to this item")
    stock_location = forms.ModelChoiceField(queryset=Location.objects.filter(is_stock_location=True, is_active=True), required=False, label="Returned stock (stores location)")
    returned_by = forms.ModelChoiceField(queryset=Employee.objects.filter(is_active=True), required=False, widget=SearchableSelect(), label="Return from name")
    return_from_division = forms.ModelChoiceField(queryset=Division.objects.all(), required=False, label="Return from division", help_text="Leave blank to take the returning employee's division.")
    voucher_number = forms.CharField(max_length=100, required=False, label="Return voucher no.")
    movement_date = forms.DateField(initial=timezone.localdate, widget=AppDateInput(), label="Return voucher date")
    material_category = forms.ChoiceField(choices=AssetMovement.MaterialCategory.choices)
    return_clause = forms.ChoiceField(choices=[("", "---------")] + list(AssetMovement.ReturnClause.choices), label="Return clause")
    remarks = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))


class MovementActionForm(forms.Form):
    def __init__(self, *args, movement, reject, **kwargs):
        super().__init__(*args, **kwargs)
        if reject:
            self.fields["reason"] = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), label="Rejection reason")
            return
        status = movement.workflow_status
        Status = AssetMovement.WorkflowStatus
        is_return = movement.movement_type == AssetMovement.Type.RETURN
        if is_return and status in {Status.PENDING_CA, Status.PENDING_SO}:
            for name in ("return_clause", "material_category"):
                field = AssetMovement._meta.get_field(name)
                self.fields[name] = forms.ChoiceField(
                    choices=field.choices, initial=getattr(movement, name), label=field.verbose_name.capitalize(),
                )
        if status == Status.PENDING_SO:
            self.fields["assigned_da"] = UserChoiceField(
                queryset=dealing_assistants(), initial=movement.assigned_da_id, label="Assign to DA",
                empty_label="Choose the DA who will complete this entry",
                help_text="Only the chosen DA can complete the entry. The finished job comes back to SO-Stores.",
            )
        if is_return and status in {Status.PENDING_SO, Status.PENDING_DA}:
            self.fields["stock_location"] = forms.ModelChoiceField(
                queryset=Location.objects.filter(is_active=True, is_stock_location=True),
                required=False, initial=movement.to_location_id, label="Stores location",
            )
        if is_return and status == Status.PENDING_DA:
            record = getattr(movement.asset, "disposal_record", None)
            self.fields["lot_name"] = forms.CharField(
                required=False, max_length=150, label="Disposal or auction lot",
                initial=getattr(record, "lot_name", "") or default_lot_name(movement),
                help_text="The item is listed under this lot on the Disposal tab.",
            )
        if (is_return and status in {Status.PENDING_CA, Status.PENDING_SO}) or status == Status.PENDING_SO_CLOSE:
            self.fields["remarks"] = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))
