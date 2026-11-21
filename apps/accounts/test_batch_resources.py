"""账户和商品批量管理：资产结转、默认账户同步、历史价格与整批回滚。"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from apps.dashboard.asset_services import AssetSnapshotService
from apps.dashboard.models import UserAssetMonthlySnapshot
from apps.preferences.models import UserPreference
from apps.preferences.services import PreferenceService
from apps.products.models import Product, ProductPriceRecord
from apps.products.services import ProductService
from common.exceptions import BusinessException
from .models import Account


class BatchResourcesTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="resources-owner")
        self.other = get_user_model().objects.create_user(username="resources-other")
        self.client.force_authenticate(user=self.user)
        self.cash = Account.objects.create(user=self.user, name="现金", account_type="cash", balance=1000, initial_balance=800, is_default=True, sort_order=9)
        self.credit = Account.objects.create(user=self.user, name="信用卡", account_type="credit_card", balance=-100)
        self.foreign = Account.objects.create(user=self.other, name="别人账户", account_type="cash", balance=500)
        self.preference = UserPreference.objects.create(user=self.user, default_account=self.cash, currency="USD", theme="dark", page_size=50)
        self.product1 = Product.objects.create(user=self.user, name="电脑", brand="品牌", model_name="型号", note="备注")
        self.product2 = Product.objects.create(user=self.user, name="手机")
        self.foreign_product = Product.objects.create(user=self.other, name="别人商品")
        self.price = ProductPriceRecord.objects.create(user=self.user, product=self.product1, price=5000, recorded_date=date(2026, 11, 1), platform="商城")
        self.sequence = 0

    def post(self, path, data, key=None):
        self.sequence += 1
        return self.client.post("/api/v1/" + path, data, format="json", HTTP_IDEMPOTENCY_KEY=key or f"resources-{self.sequence}")

    def assert_ok(self, response, ids):
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["data"], {"count": len(set(ids)), "ids": sorted(set(ids))})

    def test_disable_accounts_keeps_balances_metadata_and_clears_default_preference(self):
        self.assert_ok(self.post("accounts/batch-status/", {"ids": [self.credit.id, self.cash.id, self.cash.id], "action": "disable"}), [self.cash.id, self.credit.id])
        self.cash.refresh_from_db()
        self.credit.refresh_from_db()
        self.preference.refresh_from_db()
        self.assertFalse(self.cash.is_active)
        self.assertFalse(self.cash.is_default)
        self.assertFalse(self.credit.is_active)
        self.assertIsNone(self.preference.default_account_id)
        self.assertEqual((self.preference.currency, self.preference.theme, self.preference.page_size), ("USD", "dark", 50))
        self.assertEqual((self.cash.name, self.cash.balance, self.cash.initial_balance, self.cash.sort_order), ("现金", Decimal("1000"), Decimal("800"), 9))
        self.assertEqual(self.credit.balance, Decimal("-100"))

    def test_reenable_never_restores_default_or_modifies_money(self):
        ids = [self.cash.id, self.credit.id]
        for action in ("disable", "enable", "enable"):
            self.assert_ok(self.post("accounts/batch-status/", {"ids": ids, "action": action}), ids)
        self.cash.refresh_from_db()
        self.credit.refresh_from_db()
        self.preference.refresh_from_db()
        self.assertTrue(self.cash.is_active)
        self.assertFalse(self.cash.is_default)
        self.assertTrue(self.credit.is_active)
        self.assertIsNone(self.preference.default_account_id)
        self.assertEqual(self.cash.balance, Decimal("1000"))

    def test_disabling_nondefault_account_preserves_other_default(self):
        self.assert_ok(self.post("accounts/batch-status/", {"ids": [self.credit.id], "action": "disable"}), [self.credit.id])
        self.preference.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(self.preference.default_account_id, self.cash.id)
        self.assertTrue(self.cash.is_default)

    def test_enable_active_default_preserves_it_without_setting_other_default(self):
        self.assert_ok(self.post("accounts/batch-status/", {"ids": [self.cash.id, self.credit.id], "action": "enable"}), [self.cash.id, self.credit.id])
        self.preference.refresh_from_db()
        self.assertEqual(self.preference.default_account_id, self.cash.id)
        self.assertEqual(Account.objects.filter(user=self.user, is_default=True).count(), 1)

    def test_disable_closes_previous_month_before_changing_asset_membership(self):
        with patch("django.utils.timezone.localdate", return_value=date(2026, 10, 31)):
            AssetSnapshotService.prepare_user(self.user)
        with patch("django.utils.timezone.localdate", return_value=date(2026, 11, 1)):
            self.assert_ok(self.post("accounts/batch-status/", {"ids": [self.cash.id], "action": "disable"}), [self.cash.id])
            comparison = AssetSnapshotService.get_comparison(self.user)
        previous = UserAssetMonthlySnapshot.objects.get(user=self.user, month=date(2026, 10, 1))
        self.assertTrue(previous.is_closed)
        self.assertEqual(previous.net_assets, Decimal("900"))
        self.assertEqual(comparison["current_net_assets"], "-100.00")
        self.assertEqual(comparison["previous_net_assets"], "900.00")

    def test_invalid_foreign_and_deleted_account_roll_back_snapshot_and_preference(self):
        deleted = Account.objects.create(user=self.user, name="已删除", is_deleted=True)
        for invalid in (self.foreign.id, deleted.id, 999999):
            self.assertEqual(self.post("accounts/batch-status/", {"ids": [self.cash.id, invalid], "action": "disable"}).status_code, 400)
            self.cash.refresh_from_db()
            self.preference.refresh_from_db()
            self.assertTrue(self.cash.is_active)
            self.assertTrue(self.cash.is_default)
            self.assertEqual(self.preference.default_account_id, self.cash.id)
            self.assertFalse(UserAssetMonthlySnapshot.objects.filter(user=self.user).exists())

    def test_late_account_save_failure_rolls_back_previous_updates_and_key(self):
        original = Account.save

        def fail_second(row, *args, **kwargs):
            if row.id == self.credit.id:
                raise BusinessException("模拟后续保存失败")
            return original(row, *args, **kwargs)

        data = {"ids": [self.cash.id, self.credit.id], "action": "disable"}
        with patch.object(Account, "save", fail_second):
            response = self.post("accounts/batch-status/", data, "account-retry")
        self.assertEqual(response.status_code, 400)
        self.assertIn(str(self.credit.id), response.data["message"])
        self.cash.refresh_from_db()
        self.assertTrue(self.cash.is_active)
        self.assertTrue(self.cash.is_default)
        self.assertFalse(UserAssetMonthlySnapshot.objects.exists())
        self.assert_ok(self.post("accounts/batch-status/", data, "account-retry"), [self.cash.id, self.credit.id])

    def test_preference_sync_failure_rolls_back_accounts_and_snapshot(self):
        with patch.object(PreferenceService, "get_or_create_preference", side_effect=BusinessException("模拟偏好同步失败")):
            response = self.post("accounts/batch-status/", {"ids": [self.cash.id], "action": "disable"})
        self.assertEqual(response.status_code, 400)
        self.cash.refresh_from_db()
        self.assertTrue(self.cash.is_active)
        self.assertTrue(self.cash.is_default)
        self.assertFalse(UserAssetMonthlySnapshot.objects.exists())

    def test_missing_preference_is_initialized_and_currency_is_preserved(self):
        self.preference.delete()
        self.assert_ok(self.post("accounts/batch-status/", {"ids": [self.credit.id], "action": "disable"}), [self.credit.id])
        preference = UserPreference.objects.get(user=self.user)
        self.assertEqual(preference.default_account_id, self.cash.id)

    def test_product_enable_disable_preserves_fields_and_price_history(self):
        ids = [self.product1.id, self.product2.id]
        for action, active in (("disable", False), ("disable", False), ("enable", True)):
            self.assert_ok(self.post("products/batch-status/", {"ids": ids, "action": action}), ids)
            self.product1.refresh_from_db()
            self.assertEqual(self.product1.is_active, active)
        self.assertEqual((self.product1.name, self.product1.brand, self.product1.model_name, self.product1.note), ("电脑", "品牌", "型号", "备注"))
        self.assertEqual(ProductPriceRecord.objects.get(pk=self.price.pk).price, Decimal("5000"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.balance, Decimal("1000"))

    def test_product_delete_is_logical_retains_prices_and_supports_inactive_products(self):
        self.product2.is_active = False
        self.product2.save()
        self.assert_ok(self.post("products/batch-delete/", {"ids": [self.product1.id, self.product2.id]}), [self.product1.id, self.product2.id])
        self.assertEqual(Product.objects.filter(user=self.user, is_deleted=True, is_active=False).count(), 2)
        self.assertTrue(ProductPriceRecord.objects.filter(pk=self.price.pk, product_id=self.product1.id).exists())

    def test_product_foreign_deleted_missing_ids_are_rejected_without_partial_changes(self):
        deleted = Product.objects.create(user=self.user, name="已删除", is_deleted=True)
        for invalid in (self.foreign_product.id, deleted.id, 999999):
            for path, extra in (("products/batch-status/", {"action": "disable"}), ("products/batch-delete/", {})):
                self.assertEqual(self.post(path, {"ids": [self.product1.id, invalid], **extra}).status_code, 400)
                self.product1.refresh_from_db()
                self.assertTrue(self.product1.is_active)
                self.assertFalse(self.product1.is_deleted)

    def test_late_product_service_failure_rolls_back_both_operations(self):
        for action, method, path in (("disable", "update_product", "products/batch-status/"), (None, "delete_product", "products/batch-delete/")):
            original = getattr(ProductService, method)

            def fail_second(user, product_id, *args):
                if product_id == self.product2.id:
                    raise BusinessException("模拟后续商品失败")
                return original(user, product_id, *args)

            data = {"ids": [self.product1.id, self.product2.id]}
            if action:
                data["action"] = action
            with patch.object(ProductService, method, side_effect=fail_second):
                self.assertEqual(self.post(path, data).status_code, 400)
            self.product1.refresh_from_db()
            self.assertTrue(self.product1.is_active)
            self.assertFalse(self.product1.is_deleted)

    def test_three_routes_replay_success_and_reject_changed_requests(self):
        cases = (("accounts/batch-status/", self.cash.id, {"action": "disable"}),
                 ("products/batch-status/", self.product1.id, {"action": "disable"}),
                 ("products/batch-delete/", self.product2.id, {}))
        for path, target, extra in cases:
            data = {"ids": [target, target], **extra}
            key = "replay-" + str(self.sequence)
            first = self.post(path, data, key)
            self.assert_ok(first, [target])
            second = self.post(path, data, key)
            self.assertEqual(second.data, first.data)
            self.assertEqual(second["Idempotency-Replayed"], "true")
            self.assertEqual(self.post(path, {**data, "ids": [target]}, key).status_code, 409)

    def test_three_routes_validate_auth_keys_ids_and_status_actions(self):
        cases = (("accounts/batch-status/", {"action": "disable"}), ("products/batch-status/", {"action": "disable"}), ("products/batch-delete/", {}))
        for path, extra in cases:
            for ids in ([], [0], [True], [1.5], ["bad"], [1] * 101):
                self.assertEqual(self.post(path, {"ids": ids, **extra}).status_code, 400)
            self.assertEqual(self.client.post("/api/v1/" + path, {"ids": [1], **extra}, format="json").status_code, 400)
        for path in ("accounts/batch-status/", "products/batch-status/"):
            self.assertEqual(self.post(path, {"ids": [1], "action": "delete"}).status_code, 400)
        self.client.force_authenticate(user=None)
        for path, extra in cases:
            self.assertEqual(self.post(path, {"ids": [1], **extra}).status_code, 401)

    def test_hundred_products_are_supported(self):
        ids = [Product.objects.create(user=self.user, name=f"商品{i}").id for i in range(100)]
        self.assert_ok(self.post("products/batch-status/", {"ids": ids, "action": "disable"}), ids)
        self.assertEqual(Product.objects.filter(id__in=ids, is_active=False).count(), 100)
