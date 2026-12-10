from django import forms
from apps.core.widgets import AppDateInput, SearchableSelect
from .models import DisposalRecord
from .services import OUTCOME_ASSET_STATUS


class DisposalForm(forms.ModelForm):
    class Meta:
        model = DisposalRecord
        exclude = ["approved_by"]
        widgets = {"asset": SearchableSelect(), "write_off_om_date": AppDateInput(), "passout_date": AppDateInput(), "remarks": forms.Textarea(attrs={"rows": 3})}
    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        # Stores and DA can classify returned assets into lots.
        if not user.has_perm("disposal.classify_lot"):
            self.fields["lot_name"].disabled = True
            self.fields["lot_name"].help_text = "Lot classification is available to SO-Stores and DA."


OUTCOME_LABELS = {
    DisposalRecord.Status.AUCTIONED: "Sold in auction",
    DisposalRecord.Status.WRITTEN_OFF: "Written off",
    DisposalRecord.Status.PASSED_OUT: "Passed out",
}


class DisposeItemsForm(forms.ModelForm):
    """Checkout form of the disposal cart: one sale / write-off / passout for every item in it."""
    outcome = forms.ChoiceField(choices=[(status, OUTCOME_LABELS[status]) for status in OUTCOME_ASSET_STATUS],
                                initial=DisposalRecord.Status.AUCTIONED, widget=forms.RadioSelect, label="Dispose by")
    # Section each field belongs to; the page shows only the section of the chosen outcome.
    SECTIONS = {
        DisposalRecord.Status.AUCTIONED: ["auction_id", "h1_buyer", "emd_amount", "realized_sale_value"],
        DisposalRecord.Status.WRITTEN_OFF: ["write_off_om_no", "write_off_om_date"],
        DisposalRecord.Status.PASSED_OUT: ["passout_for", "passout_type", "passout_no", "passout_date"],
    }
    REQUIRED = {
        DisposalRecord.Status.AUCTIONED: ["h1_buyer", "realized_sale_value"],
        DisposalRecord.Status.WRITTEN_OFF: ["write_off_om_no"],
        DisposalRecord.Status.PASSED_OUT: ["passout_no"],
    }

    class Meta:
        model = DisposalRecord
        fields = [
            "lot_name", "disposal_file_no", "financial_year", "auction_id", "h1_buyer", "emd_amount",
            "realized_sale_value", "write_off_om_no", "write_off_om_date",
            "passout_for", "passout_type", "passout_no", "passout_date", "remarks",
        ]
        labels = {"h1_buyer": "Buyer (H1 bidder)", "realized_sale_value": "Total sale value for these items",
                  "lot_name": "Lot name", "disposal_file_no": "Disposal file No.", "emd_amount": "EMD amount",
                  "write_off_om_no": "Write-off OM No.", "write_off_om_date": "Write-off OM date",
                  "passout_for": "Passout for", "passout_type": "Passout type", "passout_no": "Passout No.",
                  "passout_date": "Passout date"}
        help_texts = {"realized_sale_value": "Shared equally across the items in the cart."}
        widgets = {"write_off_om_date": AppDateInput(), "passout_date": AppDateInput(),
                   "remarks": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["lot_name"].required = True
        for outcome, names in self.SECTIONS.items():
            for name in names:
                self.fields[name].section = outcome

    def clean(self):
        cleaned = super().clean()
        for name in self.REQUIRED.get(cleaned.get("outcome"), []):
            if cleaned.get(name) in (None, ""):
                self.add_error(name, "This field is required for the chosen disposal.")
        # Drop details of the outcomes that were not chosen.
        for outcome, names in self.SECTIONS.items():
            if outcome != cleaned.get("outcome"):
                for name in names:
                    cleaned[name] = None if isinstance(self.fields[name], (forms.DateField, forms.DecimalField)) else ""
        return cleaned

    def details(self):
        return {name: self.cleaned_data[name] for name in self.Meta.fields}
