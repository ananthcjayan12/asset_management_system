from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from apps.assets.models import Asset
from apps.core.models import Location
from apps.core.roles import ensure_groups
from apps.movements.services import return_asset
from .models import DisposalRecord


class DisposalTests(TestCase):
    def setUp(self):
        ensure_groups()
        User = get_user_model()
        self.stores = User.objects.create_user("stores", password="x"); self.stores.groups.add(Group.objects.get(name="Stores Officer"))
        self.asset_admin = User.objects.create_user("assetadmin", password="x"); self.asset_admin.groups.add(Group.objects.get(name="Asset Administrator"))
        self.viewer = User.objects.create_user("viewer", password="x"); self.viewer.groups.add(Group.objects.get(name="Report Viewer"))
        self.stock = Location.objects.create(name="Stores", room_no="S1", is_stock_location=True)
        self.asset = Asset.objects.create(brief_description="Old printer", nc_no="NC-1")
        return_asset(asset=self.asset, stock_location=self.stock, returned_by=None, approved_by=self.stores, return_clause="Unserviceable")

    def returned(self, description, lot):
        asset = Asset.objects.create(brief_description=description)
        movement = return_asset(asset=asset, stock_location=self.stock, returned_by=None, approved_by=self.stores, return_clause="Obsolete")
        movement.material_category = "E-Waste"; movement.save()
        DisposalRecord.objects.create(asset=asset, lot_name=lot)
        return asset

    def test_lot_classification_is_available_to_da_and_stores(self):
        self.client.force_login(self.asset_admin)
        response = self.client.get("/disposal/new/")
        self.assertFalse(response.context["form"].fields["lot_name"].disabled)
        self.assertContains(response, ">Save<")
        self.client.force_login(self.stores)
        self.assertFalse(self.client.get("/disposal/new/").context["form"].fields["lot_name"].disabled)

    def test_stores_returns_tab_is_view_only_with_lot_counts(self):
        self.returned("Monitor", "LOT 1 - E-WASTE")
        self.returned("CPU", "LOT 1 - E-WASTE")
        self.client.force_login(self.stores)
        response = self.client.get("/disposal/?tab=returns&clause=Unserviceable")
        self.assertContains(response, "Old printer")
        self.assertNotContains(response, "Monitor")  # filtered out by clause
        for text in ("New record", "Classify into lot", "Return type", "Disposal cart"):
            self.assertNotContains(response, text)
        self.assertIn(("LOT 1 - E-WASTE", 2), response.context["lot_summary"])
        self.assertIn(("Not yet in a lot", 1), response.context["lot_summary"])
        self.assertNotContains(self.client.get("/disposal/?tab=returns&clause=Surplus"), "Old printer")

    def test_disposal_tab_lists_returned_items_with_checkboxes(self):
        self.client.force_login(self.stores)
        response = self.client.get("/disposal/")
        self.assertEqual(response.context["tab"], "disposal")
        self.assertContains(response, f'name="asset" value="{self.asset.pk}"')
        self.assertContains(response, "Add selected to cart")
        # A viewer sees the list but cannot select or sell.
        self.client.force_login(self.viewer)
        response = self.client.get("/disposal/")
        self.assertContains(response, "Old printer")
        self.assertNotContains(response, 'name="asset"')
        self.assertEqual(self.client.get(reverse("disposal:cart")).status_code, 403)

    def test_cart_sells_selected_items_in_one_go(self):
        monitor = self.returned("Monitor", "LOT 1 - E-WASTE")
        keep = self.returned("Keyboard", "LOT 1 - E-WASTE")
        self.client.force_login(self.stores)
        self.client.post(reverse("disposal:cart_add"), {"asset": [self.asset.pk, monitor.pk, 999999]})
        self.assertEqual(self.client.session["disposal_cart"], sorted([self.asset.pk, monitor.pk]))
        cart = self.client.get(reverse("disposal:cart"))
        self.assertContains(cart, "2 items selected")
        self.assertContains(cart, "Old printer")
        self.assertNotContains(cart, "Keyboard")

        missing = self.client.post(reverse("disposal:cart"), {"outcome": "AUCTIONED", "lot_name": "LOT 1"})
        self.assertContains(missing, "required for the chosen disposal")
        response = self.client.post(reverse("disposal:cart"), {
            "outcome": "AUCTIONED", "lot_name": "LOT 1 - E-WASTE", "auction_id": "MSTC-9",
            "h1_buyer": "Recycler Ltd", "realized_sale_value": "100.01", "disposal_file_no": "F-1",
        })
        self.assertRedirects(response, "/disposal/?tab=disposal")
        records = DisposalRecord.objects.filter(asset__in=[self.asset, monitor]).order_by("asset_id")
        self.assertEqual([r.status for r in records], ["AUCTIONED", "AUCTIONED"])
        self.assertEqual(sum(r.apportioned_sale_value for r in records), Decimal("100.01"))
        self.assertEqual({r.h1_buyer for r in records}, {"Recycler Ltd"})
        for asset in (self.asset, monitor):
            asset.refresh_from_db()
            self.assertEqual(asset.current_status, Asset.Status.DISPOSED)
        keep.refresh_from_db()
        self.assertEqual(keep.current_status, Asset.Status.IN_STOCK)
        self.assertEqual(self.client.session["disposal_cart"], [])
        listing = self.client.get("/disposal/")
        self.assertNotContains(listing, f'name="asset" value="{monitor.pk}"')
        self.assertContains(listing, "Recycler Ltd")

    def test_write_off_from_cart(self):
        self.client.force_login(self.asset_admin)
        self.client.post(reverse("disposal:cart_add"), {"asset": [self.asset.pk]})
        self.client.post(reverse("disposal:cart"), {
            "outcome": "WRITTEN_OFF", "lot_name": "Write-off 1", "write_off_om_no": "OM-7", "h1_buyer": "ignored",
        })
        record = DisposalRecord.objects.get(asset=self.asset)
        self.assertEqual((record.status, record.write_off_om_no, record.h1_buyer), ("WRITTEN_OFF", "OM-7", ""))
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.current_status, Asset.Status.WRITTEN_OFF)
