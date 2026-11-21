"""批量接口回归：验证权限、余额、整批回滚、请求重放和原业务状态规则。"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import Account
from apps.budgets.models import Budget
from apps.categories.models import Category
from apps.dashboard.models import UserAssetMonthlySnapshot
from apps.savings.models import SavingsGoal
from apps.tags.models import Tag
from common.exceptions import BusinessException
from .models import Transaction, ApiIdempotencyRecord
from .services import TransactionService


class BatchOperationsTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="batch-owner")
        self.other = get_user_model().objects.create_user(username="batch-other")
        self.client.force_authenticate(user=self.user)
        self.account = Account.objects.create(user=self.user, name="现金", account_type="cash", balance="1000")
        self.other_account = Account.objects.create(user=self.other, name="他人账户", account_type="cash", balance="1000")
        self.category = Category.objects.create(user=self.user, name="餐饮", category_type="expense")
        self.income_category = Category.objects.create(user=self.user, name="工资", category_type="income")
        self.new_category = Category.objects.create(user=None, is_system=True, name="交通", category_type="expense")
        self.tag = Tag.objects.create(user=self.user, name="报销")
        self.old_tag = Tag.objects.create(user=self.user, name="原标签")
        self.foreign_tag = Tag.objects.create(user=self.other, name="其他标签")
        self.key = 0

    def post(self, path, data, key=None):
        self.key += 1
        return self.client.post("/api/v1/" + path, data, format="json", HTTP_IDEMPOTENCY_KEY=key or f"batch-test-{self.key}")

    def bill(self, amount="10", kind="expense", deleted=False, user=None, **extra):
        return Transaction.objects.create(
            user=user or self.user, account=self.other_account if user else self.account,
            category=self.income_category if kind == "income" else self.category,
            transaction_type=kind, amount=amount, transaction_time=timezone.now(),
            status="deleted" if deleted else "normal", **extra,
        )

    def balance(self):
        self.account.refresh_from_db()
        return self.account.balance

    def goal(self, **extra):
        return SavingsGoal.objects.create(user=self.user, name="旅行", target_amount=100, **extra)

    def budget(self, month=1, **extra):
        return Budget.objects.create(user=self.user, year=2026, month=month, budget_type="overall", amount=1000, **extra)

    def assert_ok(self, response, ids):
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["data"], {"count": len(set(ids)), "ids": sorted(set(ids))})

    def test_delete_deduplicates_and_replay_never_changes_balance_twice(self):
        expense, income = self.bill("50"), self.bill("20", "income")
        data = {"ids": [income.id, expense.id, expense.id]}
        first = self.post("transactions/batch-delete/", data, "delete-once")
        self.assert_ok(first, data["ids"])
        self.assertEqual(self.balance(), Decimal("1030"))
        second = self.post("transactions/batch-delete/", data, "delete-once")
        self.assertEqual(second.data, first.data)
        self.assertEqual(second["Idempotency-Replayed"], "true")
        self.assertEqual(self.balance(), Decimal("1030"))
        self.assertEqual(Transaction.objects.filter(status="deleted").count(), 2)

    def test_request_key_conflict_for_other_body_and_operation(self):
        row = self.bill()
        self.post("transactions/batch-category/", {"ids": [row.id], "category_id": self.category.id}, "shared")
        response = self.post("transactions/batch-category/", {"ids": [row.id], "category_id": self.new_category.id}, "shared")
        self.assertEqual(response.status_code, 409)
        response = self.post("transactions/batch-delete/", {"ids": [row.id]}, "shared")
        self.assertEqual(response.status_code, 409)

    def test_delete_invalid_or_foreign_id_changes_nothing_including_snapshot(self):
        own, foreign = self.bill(), self.bill(user=self.other)
        for invalid in (foreign.id, 999999):
            response = self.post("transactions/batch-delete/", {"ids": [own.id, invalid]})
            self.assertEqual(response.status_code, 400)
            self.assertIn(str(invalid), response.data["message"])
            own.refresh_from_db()
            self.assertEqual(own.status, "normal")
            self.assertEqual(self.balance(), Decimal("1000"))
            self.assertFalse(UserAssetMonthlySnapshot.objects.exists())

    def test_late_delete_error_rolls_back_earlier_balance_state_and_request_key(self):
        first, second = self.bill(), self.bill()
        original = TransactionService.delete_transaction

        def fail_second(user, row_id):
            if row_id == second.id:
                raise BusinessException("模拟后续记录失败")
            return original(user, row_id)

        with patch.object(TransactionService, "delete_transaction", side_effect=fail_second):
            response = self.post("transactions/batch-delete/", {"ids": [first.id, second.id]}, "retry-after-failure")
        self.assertEqual(response.status_code, 400)
        self.assertIn(str(second.id), response.data["message"])
        self.assertEqual(Transaction.objects.filter(status="normal").count(), 2)
        self.assertEqual(self.balance(), Decimal("1000"))
        self.assertFalse(ApiIdempotencyRecord.objects.filter(request_key="retry-after-failure").exists())
        self.assert_ok(self.post("transactions/batch-delete/", {"ids": [first.id, second.id]}, "retry-after-failure"), [first.id, second.id])

    def test_restore_reapplies_balances_preserves_images_tags_and_ids(self):
        a, b = self.bill("100", deleted=True), self.bill("40", "income", deleted=True)
        a.tags.add(self.tag)
        result = self.post("transactions/batch-restore/", {"ids": [b.id, a.id]})
        self.assert_ok(result, [a.id, b.id])
        self.assertEqual(self.balance(), Decimal("940"))
        self.assertEqual(list(a.tags.values_list("id", flat=True)), [self.tag.id])
        self.assertEqual(Transaction.objects.count(), 2)

    def test_restore_insufficient_balance_rolls_back_first_success(self):
        a, b = self.bill("600", deleted=True), self.bill("600", deleted=True)
        response = self.post("transactions/batch-restore/", {"ids": [a.id, b.id]})
        self.assertEqual(response.status_code, 400)
        self.assertIn(str(b.id), response.data["message"])
        self.assertEqual(self.balance(), Decimal("1000"))
        self.assertEqual(Transaction.objects.filter(status="deleted").count(), 2)
        self.assertFalse(UserAssetMonthlySnapshot.objects.exists())

    def test_restore_individual_overrides_and_invalid_override_definitions(self):
        row = self.bill(deleted=True)
        self.category.is_active = False
        self.category.save()
        data = {"ids": [row.id], "overrides": [{"id": row.id, "category_id": self.new_category.id}]}
        self.assert_ok(self.post("transactions/batch-restore/", data), [row.id])
        row.refresh_from_db()
        self.assertEqual(row.category_id, self.new_category.id)
        for overrides in ([{"id": 999}], [{"id": row.id}, {"id": row.id}]):
            self.assertEqual(self.post("transactions/batch-restore/", {"ids": [row.id], "overrides": overrides}).status_code, 400)

    def test_restore_foreign_account_override_rejected(self):
        row = self.bill(deleted=True)
        response = self.post("transactions/batch-restore/", {"ids": [row.id], "overrides": [{"id": row.id, "account_id": self.other_account.id}]})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.balance(), Decimal("1000"))

    def test_category_only_changes_category_and_no_money(self):
        a, b = self.bill(), self.bill()
        self.assert_ok(self.post("transactions/batch-category/", {"ids": [a.id, b.id], "category_id": self.new_category.id}), [a.id, b.id])
        self.assertEqual(Transaction.objects.filter(category=self.new_category).count(), 2)
        self.assertEqual(self.balance(), Decimal("1000"))
        self.assertFalse(UserAssetMonthlySnapshot.objects.exists())

    def test_mixed_type_category_failure_rolls_back_previous_change(self):
        a, b = self.bill(), self.bill(kind="income")
        response = self.post("transactions/batch-category/", {"ids": [a.id, b.id], "category_id": self.new_category.id})
        self.assertEqual(response.status_code, 400)
        a.refresh_from_db()
        self.assertEqual(a.category_id, self.category.id)

    def test_unavailable_foreign_and_fake_system_categories_rejected(self):
        a = self.bill()
        foreign = Category.objects.create(user=self.other, name="他人", category_type="expense")
        self.category.is_active = False
        self.category.save()
        for category_id in (foreign.id, self.category.id, 999999):
            self.assertEqual(self.post("transactions/batch-category/", {"ids": [a.id], "category_id": category_id}).status_code, 400)

    def test_tags_append_remove_and_duplicate_tags_preserve_other_relations(self):
        a, b = self.bill(), self.bill()
        a.tags.add(self.old_tag)
        for action in ("add", "add", "remove", "remove"):
            self.assert_ok(self.post("transactions/batch-tags/", {"ids": [a.id, b.id], "action": action, "tag_ids": [self.tag.id, self.tag.id]}), [a.id, b.id])
        self.assertEqual(list(a.tags.values_list("id", flat=True)), [self.old_tag.id])
        self.assertEqual(self.balance(), Decimal("1000"))

    def test_foreign_and_deleted_tags_roll_back_entire_batch(self):
        row = self.bill()
        self.old_tag.is_deleted = True
        self.old_tag.save()
        for invalid in (self.foreign_tag.id, self.old_tag.id):
            response = self.post("transactions/batch-tags/", {"ids": [row.id], "action": "add", "tag_ids": [self.tag.id, invalid]})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(row.tags.count(), 0)

    def test_savings_pause_resume_keeps_money_and_overdue_rules(self):
        a, b = self.goal(deadline=date(2000, 1, 1)), self.goal()
        for action, status in (("pause", "paused"), ("resume", "active")):
            self.assert_ok(self.post("savings/goals/batch-status/", {"ids": [b.id, a.id], "action": action}), [a.id, b.id])
            a.refresh_from_db()
            self.assertEqual(a.status, status)
            self.assertEqual(a.current_amount, 0)
        detail = self.client.get(f"/api/v1/savings/goals/{a.id}/")
        self.assertTrue(detail.data["data"]["is_overdue"])

    def test_completed_or_repeated_savings_status_rolls_back_all(self):
        a, b = self.goal(), self.goal(status="completed", current_amount=100)
        response = self.post("savings/goals/batch-status/", {"ids": [a.id, b.id], "action": "pause"})
        self.assertEqual(response.status_code, 400)
        a.refresh_from_db()
        self.assertEqual(a.status, "active")
        for action in ("resume",):
            self.assertEqual(self.post("savings/goals/batch-status/", {"ids": [a.id], "action": action}).status_code, 400)

    def test_budget_enable_disable_delete_are_atomic_and_logical(self):
        a, b = self.budget(), self.budget(month=2)
        for action, active in (("disable", False), ("enable", True)):
            self.assert_ok(self.post("budgets/batch-status/", {"ids": [a.id, b.id], "action": action}), [a.id, b.id])
            a.refresh_from_db()
            self.assertEqual(a.is_active, active)
            self.assertEqual(a.amount, 1000)
        self.assert_ok(self.post("budgets/batch-delete/", {"ids": [a.id, b.id]}), [a.id, b.id])
        self.assertEqual(Budget.objects.filter(is_deleted=True, is_active=False).count(), 2)
        self.assertEqual(Budget.objects.count(), 2)

    def test_budget_and_savings_foreign_missing_deleted_ids_rejected(self):
        goal, budget = self.goal(), self.budget()
        foreign_goal = SavingsGoal.objects.create(user=self.other, name="别人的", target_amount=100)
        foreign_budget = Budget.objects.create(user=self.other, year=2026, month=1, budget_type="overall", amount=100)
        cases = (
            ("savings/goals/batch-status/", goal, foreign_goal.id, {"action": "pause"}),
            ("budgets/batch-status/", budget, foreign_budget.id, {"action": "disable"}),
            ("budgets/batch-delete/", budget, foreign_budget.id, {}),
        )
        for url, own, invalid, extra in cases:
            self.assertEqual(self.post(url, {"ids": [own.id, invalid], **extra}).status_code, 400)
        goal.refresh_from_db()
        budget.refresh_from_db()
        self.assertEqual(goal.status, "active")
        self.assertTrue(budget.is_active)
        self.assertFalse(budget.is_deleted)

    def test_invalid_ids_actions_missing_keys_and_auth_rejected(self):
        row = self.bill()
        for value in ([], [0], [-1], [True], [1.5], ["bad"], list(range(1, 102)), "1,2", None):
            self.assertEqual(self.post("transactions/batch-delete/", {"ids": value}).status_code, 400)
        for path, data in (
            ("transactions/batch-tags/", {"ids": [row.id], "action": "replace", "tag_ids": [self.tag.id]}),
            ("transactions/batch-tags/", {"ids": [row.id], "action": "add", "tag_ids": []}),
            ("savings/goals/batch-status/", {"ids": [1], "action": "complete"}),
            ("budgets/batch-status/", {"ids": [1], "action": "false"}),
        ):
            self.assertEqual(self.post(path, data).status_code, 400)
        self.assertEqual(self.client.post("/api/v1/transactions/batch-delete/", {"ids": [row.id]}, format="json").status_code, 400)
        self.assertEqual(self.post("transactions/batch-delete/", {"ids": [row.id]}, "bad key!").status_code, 400)
        self.client.force_authenticate(user=None)
        self.assertEqual(self.post("transactions/batch-delete/", {"ids": [row.id]}).status_code, 401)

    def test_hundred_records_work_but_hundred_and_one_submitted_ids_are_rejected(self):
        rows = [self.bill() for _ in range(100)]
        ids = [row.id for row in rows]
        # 数量限制按原始提交条数计算，不允许先去重绕过请求上限。
        self.assertEqual(self.post("transactions/batch-category/", {"ids": ids + [ids[0]], "category_id": self.category.id}).status_code, 400)
        self.assert_ok(self.post("transactions/batch-category/", {"ids": ids, "category_id": self.new_category.id}), ids)
        self.assertEqual(Transaction.objects.filter(category=self.new_category).count(), 100)

    def test_single_bill_delete_endpoint_is_still_available_without_batch_key(self):
        row = self.bill()
        response = self.client.delete(f"/api/v1/transactions/{row.id}/")
        self.assertEqual(response.status_code, 200)
        row.refresh_from_db()
        self.assertEqual(row.status, "deleted")
        self.assertEqual(self.balance(), Decimal("1010"))

    def test_restoring_to_credit_card_keeps_existing_negative_balance_rule(self):
        row = self.bill("2000", deleted=True)
        credit = Account.objects.create(user=self.user, name="信用卡", account_type="credit_card")
        result = self.post("transactions/batch-restore/", {"ids": [row.id], "overrides": [{"id": row.id, "account_id": credit.id}]})
        self.assert_ok(result, [row.id])
        credit.refresh_from_db()
        self.assertEqual(credit.balance, Decimal("-2000"))

    def test_same_idempotency_key_is_isolated_between_users(self):
        own = self.bill()
        foreign = self.bill(user=self.other)
        self.assert_ok(self.post("transactions/batch-delete/", {"ids": [own.id]}, "same-key"), [own.id])
        self.client.force_authenticate(user=self.other)
        self.assert_ok(self.post("transactions/batch-delete/", {"ids": [foreign.id]}, "same-key"), [foreign.id])

    def test_completed_savings_cannot_resume_and_deleted_records_cannot_be_changed(self):
        goal = self.goal(status="completed", current_amount=100)
        self.assertEqual(self.post("savings/goals/batch-status/", {"ids": [goal.id], "action": "resume"}).status_code, 400)
        goal.is_deleted = True
        goal.save()
        self.assertEqual(self.post("savings/goals/batch-status/", {"ids": [goal.id], "action": "pause"}).status_code, 400)
        budget = self.budget(is_deleted=True, is_active=False)
        for path, extra in (("budgets/batch-status/", {"action": "enable"}), ("budgets/batch-delete/", {})):
            self.assertEqual(self.post(path, {"ids": [budget.id], **extra}).status_code, 400)
