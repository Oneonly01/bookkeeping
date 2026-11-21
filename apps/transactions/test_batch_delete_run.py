"""账户批量删除及周期批量执行：默认账户、限额、补记与整批资金回滚。"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import Account
from apps.categories.models import Category
from apps.dashboard.models import UserAssetMonthlySnapshot
from apps.preferences.models import UserPreference
from .models import Transaction, RecurringTransaction, RecurringExecution


class BatchDeleteRunTests(APITestCase):
    def setUp(self):
        self.clock = patch("django.utils.timezone.localdate", return_value=date(2026, 11, 16))
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.user = get_user_model().objects.create_user(username="delete-run-owner")
        self.other = get_user_model().objects.create_user(username="delete-run-other")
        self.client.force_authenticate(user=self.user)
        self.cash = Account.objects.create(user=self.user, name="现金", account_type="cash", balance=1000)
        self.zero = Account.objects.create(user=self.user, name="零余额默认", account_type="bank", is_default=True, sort_order=0)
        self.zero2 = Account.objects.create(user=self.user, name="第二个零余额", account_type="bank", sort_order=1)
        self.preference = UserPreference.objects.create(user=self.user, default_account=self.zero)
        self.category = Category.objects.create(user=self.user, name="餐饮", category_type="expense")
        self.income_category = Category.objects.create(user=self.user, name="工资", category_type="income")
        self.plan1 = self.plan("早餐")
        self.plan2 = self.plan("晚餐")
        self.sequence = 0

    def plan(self, name, **extra):
        return RecurringTransaction.objects.create(
            user=extra.pop("user", self.user), name=name, account=self.cash,
            category=extra.pop("category", self.category), transaction_type=extra.pop("transaction_type", "expense"),
            amount=extra.pop("amount", 10), frequency="daily",
            start_date=extra.pop("start_date", date(2026, 11, 14)),
            next_date=extra.pop("next_date", date(2026, 11, 14)), **extra,
        )

    def post(self, path, data, key=None):
        self.sequence += 1
        return self.client.post("/api/v1/" + path, data, format="json", HTTP_IDEMPOTENCY_KEY=key or f"delete-run-{self.sequence}")

    def assert_balance(self, value):
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.balance, Decimal(value))

    def test_delete_selects_default_once_outside_all_selected_accounts(self):
        response = self.post("accounts/batch-delete/", {"ids": [self.zero2.id, self.zero.id, self.zero.id]})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["data"], {"count": 2, "ids": [self.zero.id, self.zero2.id]})
        self.assertEqual(Account.objects.filter(user=self.user, is_deleted=True, is_active=False, is_default=False).count(), 2)
        self.cash.refresh_from_db()
        self.preference.refresh_from_db()
        self.assertTrue(self.cash.is_default)
        self.assertEqual(self.preference.default_account_id, self.cash.id)
        self.assert_balance("1000")

    def test_all_accounts_deleted_clears_preference_without_selecting_disabled_account(self):
        self.cash.balance = 0
        self.cash.is_active = False
        self.cash.save()
        response = self.post("accounts/batch-delete/", {"ids": [self.zero.id, self.zero2.id]})
        self.assertEqual(response.status_code, 200)
        self.preference.refresh_from_db()
        self.assertIsNone(self.preference.default_account_id)
        self.assertFalse(Account.objects.filter(user=self.user, is_default=True).exists())

    def test_delete_nondefault_preserves_existing_default(self):
        response = self.post("accounts/batch-delete/", {"ids": [self.zero2.id]})
        self.assertEqual(response.status_code, 200)
        self.preference.refresh_from_db()
        self.assertEqual(self.preference.default_account_id, self.zero.id)

    def test_nonzero_and_negative_balance_reject_entire_batch_and_snapshot(self):
        for value in (1000, -1):
            self.cash.balance = value
            self.cash.save()
            response = self.post("accounts/batch-delete/", {"ids": [self.zero.id, self.cash.id]})
            self.assertEqual(response.status_code, 400)
            self.assertIn(str(self.cash.id), response.data["message"])
            self.zero.refresh_from_db()
            self.assertFalse(self.zero.is_deleted)
            self.assertTrue(self.zero.is_default)
            self.assertFalse(UserAssetMonthlySnapshot.objects.exists())

    def test_history_remains_and_replayed_delete_does_not_select_default_twice(self):
        bill = Transaction.objects.create(user=self.user, account=self.zero, category=self.category, transaction_type="expense", amount=1, transaction_time=timezone.now())
        body = {"ids": [self.zero.id]}
        first = self.post("accounts/batch-delete/", body, "account-delete-once")
        second = self.post("accounts/batch-delete/", body, "account-delete-once")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.data, first.data)
        self.assertEqual(second["Idempotency-Replayed"], "true")
        bill.refresh_from_db()
        self.assertEqual(bill.account_id, self.zero.id)
        self.assertEqual(bill.status, "normal")
        self.assertEqual(Account.objects.filter(user=self.user, is_default=True).count(), 1)

    def test_invalid_foreign_deleted_account_rejected_before_deletion(self):
        foreign = Account.objects.create(user=self.other, name="他人")
        deleted = Account.objects.create(user=self.user, name="删除", is_deleted=True)
        for invalid in (foreign.id, deleted.id, 999999):
            self.assertEqual(self.post("accounts/batch-delete/", {"ids": [self.zero.id, invalid]}).status_code, 400)
            self.zero.refresh_from_db()
            self.assertFalse(self.zero.is_deleted)

    def test_late_delete_error_rolls_back_all_accounts_preferences_and_snapshot(self):
        original = Account.save

        def fail_second(row, *args, **kwargs):
            if row.id == self.zero2.id:
                from common.exceptions import BusinessException
                raise BusinessException("模拟后续账户失败")
            return original(row, *args, **kwargs)

        with patch.object(Account, "save", fail_second):
            response = self.post("accounts/batch-delete/", {"ids": [self.zero.id, self.zero2.id]})
        self.assertEqual(response.status_code, 400)
        self.zero.refresh_from_db()
        self.preference.refresh_from_db()
        self.assertFalse(self.zero.is_deleted)
        self.assertTrue(self.zero.is_default)
        self.assertEqual(self.preference.default_account_id, self.zero.id)
        self.assertFalse(UserAssetMonthlySnapshot.objects.exists())

    def test_batch_run_generates_ordinary_bills_with_scheduled_dates_and_balances(self):
        response = self.post("transactions/recurring/batch-run/", {"ids": [self.plan2.id, self.plan1.id]})
        self.assertEqual(response.status_code, 200, response.data)
        data = response.data["data"]
        self.assertEqual(data["count"], 2)
        self.assertEqual(data["created_count"], 6)
        self.assertFalse(data["more_due"])
        self.assertEqual(len(set(data["created_ids"])), 6)
        self.assertEqual(RecurringExecution.objects.count(), 6)
        dates = sorted(set(Transaction.objects.values_list("transaction_time__date", flat=True)))
        self.assertEqual(dates, [date(2026, 11, 14), date(2026, 11, 15), date(2026, 11, 16)])
        listing = self.client.get("/api/v1/transactions/", {"start_date": "2026-11-01", "end_date": "2026-11-30"})
        self.assertEqual(listing.data["data"]["count"], 6)
        self.assert_balance("940")

    def test_global_limit_is_shared_across_templates_and_new_key_can_continue(self):
        body = {"ids": [self.plan1.id, self.plan2.id], "limit": 4}
        first = self.post("transactions/recurring/batch-run/", body, "capped-run")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.data["data"]["created_count"], 4)
        self.assertTrue(first.data["data"]["more_due"])
        self.assertEqual([len(item["created_ids"]) for item in first.data["data"]["results"]], [3, 1])
        replay = self.post("transactions/recurring/batch-run/", body, "capped-run")
        self.assertEqual(replay.data, first.data)
        self.assert_balance("960")
        second = self.post("transactions/recurring/batch-run/", body)
        self.assertEqual(second.data["data"]["created_count"], 2)
        self.assertFalse(second.data["data"]["more_due"])
        self.assert_balance("940")

    def test_limit_exhausted_marks_remaining_templates_without_processing_them(self):
        first = self.post("transactions/recurring/batch-run/", {"ids": [self.plan1.id, self.plan2.id], "limit": 1})
        data = first.data["data"]
        self.assertEqual(data["created_count"], 1)
        self.assertFalse(data["results"][1]["processed"])
        self.assertTrue(data["results"][1]["more_due"])
        self.plan2.refresh_from_db()
        self.assertEqual(self.plan2.next_date, date(2026, 11, 14))

    def test_default_batch_limit_never_generates_more_than_hundred_bills(self):
        self.plan1.start_date = self.plan1.next_date = date(2026, 1, 1)
        self.plan1.transaction_type = "income"
        self.plan1.category = self.income_category
        self.plan1.amount = 1
        self.plan1.save()
        response = self.post("transactions/recurring/batch-run/", {"ids": [self.plan1.id, self.plan2.id]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["data"]["created_count"], 100)
        self.assertTrue(response.data["data"]["more_due"])
        self.assertFalse(response.data["data"]["results"][1]["processed"])
        self.assertEqual(Transaction.objects.count(), 100)
        self.assert_balance("1100")

    def test_failure_inside_first_template_rolls_back_earlier_periods(self):
        self.plan1.amount = 600
        self.plan1.save()
        response = self.post("transactions/recurring/batch-run/", {"ids": [self.plan1.id]}, "failed-run-retry")
        self.assertEqual(response.status_code, 400)
        self.assertIn(str(self.plan1.id), response.data["message"])
        self.assertEqual(Transaction.objects.count(), 0)
        self.assertEqual(RecurringExecution.objects.count(), 0)
        self.assertFalse(UserAssetMonthlySnapshot.objects.exists())
        self.assert_balance("1000")
        self.plan1.refresh_from_db()
        self.assertEqual(self.plan1.next_date, date(2026, 11, 14))
        self.assertEqual(self.plan1.last_error, "")
        self.plan1.amount = 10
        self.plan1.save()
        self.assertEqual(self.post("transactions/recurring/batch-run/", {"ids": [self.plan1.id]}, "failed-run-retry").status_code, 200)

    def test_later_template_failure_rolls_back_all_previous_templates(self):
        self.plan2.amount = 2000
        self.plan2.save()
        response = self.post("transactions/recurring/batch-run/", {"ids": [self.plan1.id, self.plan2.id]})
        self.assertEqual(response.status_code, 400)
        self.assertIn(str(self.plan2.id), response.data["message"])
        self.assertEqual(Transaction.objects.count(), 0)
        self.assertEqual(RecurringExecution.objects.count(), 0)
        self.plan1.refresh_from_db()
        self.assertEqual(self.plan1.next_date, date(2026, 11, 14))
        self.assert_balance("1000")

    def test_paused_future_and_ended_templates_do_not_generate_bills(self):
        self.plan1.is_active = False
        self.plan1.save()
        self.plan2.next_date = date(2026, 11, 17)
        self.plan2.save()
        ended = self.plan("结束计划", end_date=date(2026, 11, 13))
        response = self.post("transactions/recurring/batch-run/", {"ids": [self.plan1.id, self.plan2.id, ended.id]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["data"]["created_count"], 0)
        self.assertFalse(response.data["data"]["more_due"])
        self.assertEqual(Transaction.objects.count(), 0)
        self.assert_balance("1000")

    def test_expired_period_stops_at_end_date_and_subsequent_run_is_deduplicated(self):
        self.plan1.end_date = date(2026, 11, 15)
        self.plan1.save()
        body = {"ids": [self.plan1.id, self.plan1.id]}
        first = self.post("transactions/recurring/batch-run/", body)
        self.assertEqual(first.data["data"]["created_count"], 2)
        self.assertEqual(first.data["data"]["count"], 1)
        second = self.post("transactions/recurring/batch-run/", body)
        self.assertEqual(second.data["data"]["created_count"], 0)
        self.assertEqual(Transaction.objects.count(), 2)
        self.assert_balance("980")

    def test_foreign_missing_deleted_template_prevents_all_execution(self):
        foreign = self.plan("其他用户", user=self.other)
        deleted = self.plan("删除", is_deleted=True)
        for invalid in (foreign.id, deleted.id, 999999):
            self.assertEqual(self.post("transactions/recurring/batch-run/", {"ids": [self.plan1.id, invalid]}).status_code, 400)
            self.assertFalse(Transaction.objects.exists())

    def test_new_routes_validate_limits_ids_and_require_auth_key(self):
        for limit in (0, 101, -1, 1.5, "bad"):
            self.assertEqual(self.post("transactions/recurring/batch-run/", {"ids": [self.plan1.id], "limit": limit}).status_code, 400)
        for path in ("accounts/batch-delete/", "transactions/recurring/batch-run/"):
            for ids in ([], [0], [True], [1.5], [1] * 101):
                self.assertEqual(self.post(path, {"ids": ids}).status_code, 400)
            self.assertEqual(self.client.post("/api/v1/" + path, {"ids": [1]}, format="json").status_code, 400)
        self.client.force_authenticate(user=None)
        for path in ("accounts/batch-delete/", "transactions/recurring/batch-run/"):
            self.assertEqual(self.post(path, {"ids": [1]}).status_code, 401)
