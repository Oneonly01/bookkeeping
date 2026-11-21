"""第二批批量接口：分类保护、历史关联、计划启停边界、权限及事务回滚。"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import Account
from apps.budgets.models import Budget
from apps.categories.models import Category
from apps.tags.models import Tag
from apps.tags.services import TagService
from common.exceptions import BusinessException
from .models import Transaction, RecurringTransaction, RecurringExecution
from .recurring_services import RecurringTransactionService


class BatchManagementTests(APITestCase):
    endpoints = (
        ("categories/batch-status/", {"action": "disable"}),
        ("categories/batch-delete/", {}),
        ("tags/batch-delete/", {}),
        ("transactions/recurring/batch-status/", {"action": "disable"}),
        ("transactions/recurring/batch-delete/", {}),
    )

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="management-owner")
        self.other = get_user_model().objects.create_user(username="management-other")
        self.client.force_authenticate(user=self.user)
        self.account = Account.objects.create(user=self.user, name="现金", account_type="cash", balance=1000)
        self.cat1 = Category.objects.create(user=self.user, name="餐饮", category_type="expense", icon="food", color="#123456", sort_order=9)
        self.cat2 = Category.objects.create(user=self.user, name="交通", category_type="expense")
        self.system = Category.objects.create(user=None, is_system=True, name="系统", category_type="expense")
        self.foreign_cat = Category.objects.create(user=self.other, name="别人", category_type="expense")
        self.tag1 = Tag.objects.create(user=self.user, name="旅游")
        self.tag2 = Tag.objects.create(user=self.user, name="报销")
        self.foreign_tag = Tag.objects.create(user=self.other, name="别人")
        self.plan1 = self.plan("早餐")
        self.plan2 = self.plan("午餐")
        self.foreign_plan = self.plan("他人", user=self.other)
        self.plan1.tags.add(self.tag1)
        self.bill = Transaction.objects.create(
            user=self.user, account=self.account, category=self.cat1, transaction_type="expense",
            amount=10, transaction_time=timezone.now(),
        )
        self.bill.tags.add(self.tag1)
        self.execution = RecurringExecution.objects.create(template=self.plan1, scheduled_date=date(2026, 1, 1), transaction=self.bill)
        self.budget = Budget.objects.create(user=self.user, budget_type="category", category=self.cat1, year=2026, month=1, amount=100)
        self.sequence = 0

    def plan(self, name, **extra):
        return RecurringTransaction.objects.create(
            user=extra.pop("user", self.user), name=name, account=self.account,
            category=self.cat1, amount=10, transaction_type="expense", frequency="daily",
            start_date=date(2026, 1, 1), next_date=date(2026, 1, 2), **extra,
        )

    def post(self, path, data, key=None):
        self.sequence += 1
        return self.client.post("/api/v1/" + path, data, format="json", HTTP_IDEMPOTENCY_KEY=key or f"management-{self.sequence}")

    def assert_ok(self, response, ids):
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["data"], {"count": len(set(ids)), "ids": sorted(set(ids))})

    def assert_history_unchanged(self):
        self.bill.refresh_from_db()
        self.account.refresh_from_db()
        self.assertEqual(self.bill.status, "normal")
        self.assertEqual(self.bill.amount, Decimal("10"))
        self.assertEqual(self.account.balance, Decimal("1000"))
        self.assertTrue(RecurringExecution.objects.filter(pk=self.execution.id, transaction=self.bill).exists())

    def test_category_enable_disable_preserves_metadata_and_history(self):
        ids = [self.cat2.id, self.cat1.id, self.cat1.id]
        for action, active in (("disable", False), ("enable", True)):
            self.assert_ok(self.post("categories/batch-status/", {"ids": ids, "action": action}), ids)
            self.cat1.refresh_from_db()
            self.assertEqual(self.cat1.is_active, active)
            self.assertEqual((self.cat1.name, self.cat1.category_type, self.cat1.icon, self.cat1.color, self.cat1.sort_order), ("餐饮", "expense", "food", "#123456", 9))
        self.assert_history_unchanged()

    def test_category_delete_is_logical_and_preserves_all_foreign_keys(self):
        self.assert_ok(self.post("categories/batch-delete/", {"ids": [self.cat1.id, self.cat2.id]}), [self.cat1.id, self.cat2.id])
        self.cat1.refresh_from_db()
        self.bill.refresh_from_db()
        self.plan1.refresh_from_db()
        self.budget.refresh_from_db()
        self.assertTrue(self.cat1.is_deleted)
        self.assertFalse(self.cat1.is_active)
        self.assertEqual((self.bill.category_id, self.plan1.category_id, self.budget.category_id), (self.cat1.id,) * 3)
        self.assert_history_unchanged()

    def test_system_foreign_missing_and_deleted_category_reject_entire_batch(self):
        deleted = Category.objects.create(user=self.user, name="删", category_type="expense", is_deleted=True)
        for invalid in (self.system.id, self.foreign_cat.id, deleted.id, 999999):
            for path, extra in self.endpoints[:2]:
                response = self.post(path, {"ids": [self.cat1.id, invalid], **extra})
                self.assertEqual(response.status_code, 400)
                self.assertIn(str(invalid), response.data["message"])
                self.cat1.refresh_from_db()
                self.assertTrue(self.cat1.is_active)
                self.assertFalse(self.cat1.is_deleted)

    def test_category_late_save_failure_rolls_back_earlier_update(self):
        original = Category.save

        def fail_second(row, *args, **kwargs):
            if row.id == self.cat2.id:
                raise BusinessException("模拟保存失败")
            return original(row, *args, **kwargs)

        with patch.object(Category, "save", fail_second):
            response = self.post("categories/batch-status/", {"ids": [self.cat1.id, self.cat2.id], "action": "disable"}, "category-retry")
        self.assertEqual(response.status_code, 400)
        self.cat1.refresh_from_db()
        self.assertTrue(self.cat1.is_active)
        self.assert_ok(self.post("categories/batch-status/", {"ids": [self.cat1.id, self.cat2.id], "action": "disable"}, "category-retry"), [self.cat1.id, self.cat2.id])

    def test_tag_delete_preserves_bill_template_relations_but_hides_deleted_tags(self):
        self.assert_ok(self.post("tags/batch-delete/", {"ids": [self.tag1.id, self.tag2.id]}), [self.tag1.id, self.tag2.id])
        self.assertEqual(Tag.objects.filter(user=self.user, is_deleted=True).count(), 2)
        self.assertTrue(self.bill.tags.filter(pk=self.tag1.id).exists())
        self.assertTrue(self.plan1.tags.filter(pk=self.tag1.id).exists())
        detail = self.client.get(f"/api/v1/transactions/recurring/{self.plan1.id}/")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["data"]["tags"], [])
        self.assert_history_unchanged()

    def test_tag_foreign_deleted_and_late_failure_roll_back(self):
        for invalid in (self.foreign_tag.id, 999999):
            self.assertEqual(self.post("tags/batch-delete/", {"ids": [self.tag1.id, invalid]}).status_code, 400)
        original = TagService.delete_tag

        def fail_second(user, tag_id):
            if tag_id == self.tag2.id:
                raise BusinessException("模拟删除失败")
            return original(user, tag_id)

        with patch.object(TagService, "delete_tag", side_effect=fail_second):
            self.assertEqual(self.post("tags/batch-delete/", {"ids": [self.tag1.id, self.tag2.id]}).status_code, 400)
        self.tag1.refresh_from_db()
        self.assertFalse(self.tag1.is_deleted)
        self.tag2.is_deleted = True
        self.tag2.save()
        self.assertEqual(self.post("tags/batch-delete/", {"ids": [self.tag1.id, self.tag2.id]}).status_code, 400)
        self.tag1.refresh_from_db()
        self.assertFalse(self.tag1.is_deleted)

    def test_recurring_enable_disable_keeps_due_date_and_never_generates_bills(self):
        for action, active in (("disable", False), ("disable", False), ("enable", True), ("enable", True)):
            self.assert_ok(self.post("transactions/recurring/batch-status/", {"ids": [self.plan2.id, self.plan1.id], "action": action}), [self.plan1.id, self.plan2.id])
            self.plan1.refresh_from_db()
            self.assertEqual(self.plan1.is_active, active)
            self.assertEqual(self.plan1.next_date, date(2026, 1, 2))
            self.assertEqual(self.plan1.start_date, date(2026, 1, 1))
            self.assertEqual(self.plan1.amount, Decimal("10"))
            self.assertEqual(Transaction.objects.count(), 1)
        self.assert_history_unchanged()

    def test_recurring_disable_and_delete_allowed_with_invalid_references(self):
        self.account.is_active = False
        self.account.save()
        self.cat1.is_active = False
        self.cat1.save()
        self.tag1.is_deleted = True
        self.tag1.save()
        self.assert_ok(self.post("transactions/recurring/batch-status/", {"ids": [self.plan1.id, self.plan2.id], "action": "disable"}), [self.plan1.id, self.plan2.id])
        self.assert_ok(self.post("transactions/recurring/batch-delete/", {"ids": [self.plan1.id, self.plan2.id]}), [self.plan1.id, self.plan2.id])
        self.assertEqual(RecurringTransaction.objects.filter(user=self.user, is_deleted=True, is_active=False).count(), 2)
        self.assert_history_unchanged()

    def test_recurring_enable_rejects_ended_plan_and_rolls_back_earlier_enable(self):
        self.plan1.is_active = self.plan2.is_active = False
        self.plan1.save()
        self.plan2.end_date = date(2026, 1, 1)
        self.plan2.save()
        response = self.post("transactions/recurring/batch-status/", {"ids": [self.plan1.id, self.plan2.id], "action": "enable"})
        self.assertEqual(response.status_code, 400)
        self.assertIn(str(self.plan2.id), response.data["message"])
        self.assertIn("计划已结束", response.data["message"])
        self.plan1.refresh_from_db()
        self.assertFalse(self.plan1.is_active)

    def test_recurring_can_enable_unexecuted_periods_before_end_even_if_end_date_is_past(self):
        # 是否可启用按next_date与end_date比较，不能因今天已过结束日丢失尚未补记的周期。
        self.plan1.is_active = False
        self.plan1.end_date = date(2026, 1, 3)
        self.plan1.save()
        self.assert_ok(self.post("transactions/recurring/batch-status/", {"ids": [self.plan1.id], "action": "enable"}), [self.plan1.id])
        self.plan1.refresh_from_db()
        self.assertTrue(self.plan1.is_active)
        self.assertEqual(self.plan1.next_date, date(2026, 1, 2))

    def test_recurring_enable_validates_account_category_type_and_tags(self):
        cases = (
            (self.account, "is_active", False),
            (self.cat1, "is_deleted", True),
            (self.cat1, "category_type", "income"),
            (self.tag1, "is_deleted", True),
        )
        for row, field, invalid in cases:
            with self.subTest(field=field, row=type(row).__name__):
                old = getattr(row, field)
                setattr(row, field, invalid)
                row.save()
                response = self.post("transactions/recurring/batch-status/", {"ids": [self.plan1.id], "action": "enable"})
                self.assertEqual(response.status_code, 400)
                setattr(row, field, old)
                row.save()
        self.assert_history_unchanged()

    def test_recurring_foreign_missing_deleted_ids_are_rejected(self):
        deleted = self.plan("删除计划", is_deleted=True)
        for invalid in (self.foreign_plan.id, deleted.id, 999999):
            for path, extra in self.endpoints[3:]:
                self.assertEqual(self.post(path, {"ids": [self.plan1.id, invalid], **extra}).status_code, 400)
                self.plan1.refresh_from_db()
                self.assertTrue(self.plan1.is_active)
                self.assertFalse(self.plan1.is_deleted)

    def test_recurring_delete_late_error_rolls_back_earlier_delete(self):
        original = RecurringTransactionService.delete_template

        def fail_second(user, template_id):
            if template_id == self.plan2.id:
                raise BusinessException("模拟后续模板失败")
            return original(user, template_id)

        with patch.object(RecurringTransactionService, "delete_template", side_effect=fail_second):
            response = self.post("transactions/recurring/batch-delete/", {"ids": [self.plan1.id, self.plan2.id]})
        self.assertEqual(response.status_code, 400)
        self.plan1.refresh_from_db()
        self.assertFalse(self.plan1.is_deleted)
        self.assert_history_unchanged()

    def test_all_routes_share_replay_and_conflict_protection(self):
        targets = [self.cat1.id, self.cat2.id, self.tag1.id, self.plan1.id, self.plan2.id]
        for (path, extra), target in zip(self.endpoints, targets):
            with self.subTest(path=path):
                key = "route-" + str(target) + "-" + str(self.sequence)
                data = {"ids": [target, target], **extra}
                first = self.post(path, data, key)
                self.assert_ok(first, [target])
                second = self.post(path, data, key)
                self.assertEqual(second.status_code, 200)
                self.assertEqual(second.data, first.data)
                self.assertEqual(second["Idempotency-Replayed"], "true")
                self.assertEqual(self.post(path, {**data, "ids": [target]}, key).status_code, 409)

    def test_all_routes_require_authentication_and_request_key(self):
        for path, extra in self.endpoints:
            self.assertEqual(self.client.post("/api/v1/" + path, {"ids": [1], **extra}, format="json").status_code, 400)
        self.client.force_authenticate(user=None)
        for path, extra in self.endpoints:
            self.assertEqual(self.post(path, {"ids": [1], **extra}).status_code, 401)

    def test_all_routes_validate_ids_and_status_actions(self):
        for path, extra in self.endpoints:
            for ids in ([], [0], [True], [1.5], ["bad"], [1] * 101):
                self.assertEqual(self.post(path, {"ids": ids, **extra}).status_code, 400)
        for path in ("categories/batch-status/", "transactions/recurring/batch-status/"):
            self.assertEqual(self.post(path, {"ids": [1], "action": "pause"}).status_code, 400)

    def test_hundred_custom_categories_and_request_key_user_isolation(self):
        ids = [Category.objects.create(user=self.user, name=f"批量{i}", category_type="expense").id for i in range(100)]
        self.assert_ok(self.post("categories/batch-status/", {"ids": ids, "action": "disable"}, "shared-key"), ids)
        self.client.force_authenticate(user=self.other)
        self.assert_ok(self.post("categories/batch-status/", {"ids": [self.foreign_cat.id], "action": "disable"}, "shared-key"), [self.foreign_cat.id])
