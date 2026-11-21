"""验证统计接口日期倒序以及调整排序后金额、范围和用户隔离保持正确。"""
from datetime import datetime

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.accounts.models import Account
from apps.transactions.models import Transaction


class StatisticsDateOrderingTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="statistics-sort-owner")
        self.other = get_user_model().objects.create_user(username="statistics-sort-other")
        self.account = Account.objects.create(user=self.user, name="现金", account_type="cash")
        self.client.force_authenticate(user=self.user)
        # 故意打乱插入顺序，确保按业务日期排序，而不是创建顺序。
        self.bill("2026-11-08", "expense", "20.00")
        self.bill("2026-01-02", "income", "100.00")
        self.bill("2026-12-31", "income", "300.00")
        self.bill("2026-11-14", "expense", "30.00")
        self.bill("2026-11-01", "income", "200.00")
        self.bill("2026-11-14", "income", "50.00")
        self.bill("2026-11-30", "income", "999.00", status="deleted")
        self.bill("2026-11-29", "income", "999.00", user=self.other)
        self.bill("2025-12-31", "income", "999.00")

    def bill(self, day, kind, amount, **extra):
        return Transaction.objects.create(
            user=extra.pop("user", self.user), account=self.account,
            transaction_type=kind, amount=amount,
            transaction_time=timezone.make_aware(datetime.fromisoformat(day + "T12:00:00")),
            **extra,
        )

    def test_daily_trend_descends_and_same_day_amounts_stay_together(self):
        response = self.client.get("/api/v1/transactions/trend/", {
            "start_date": "2026-11-01", "end_date": "2026-11-30",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["data"], [
            {"date": "2026-11-14", "income": "50.00", "expense": "30.00", "balance": "20.00"},
            {"date": "2026-11-08", "income": "0.00", "expense": "20.00", "balance": "-20.00"},
            {"date": "2026-11-01", "income": "200.00", "expense": "0.00", "balance": "200.00"},
        ])

    def test_unbounded_trend_descends_across_years_and_months(self):
        response = self.client.get("/api/v1/transactions/trend/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["date"] for row in response.data["data"]], [
            "2026-12-31", "2026-11-14", "2026-11-08", "2026-11-01", "2026-01-02", "2025-12-31",
        ])

    def test_single_day_and_empty_trend_ranges(self):
        for day, expected_count in (("2026-11-14", 1), ("2026-11-15", 0)):
            with self.subTest(day=day):
                response = self.client.get("/api/v1/transactions/trend/", {"start_date": day, "end_date": day})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(response.data["data"]), expected_count)

    def test_yearly_months_descend_keep_zero_months_and_correct_totals(self):
        response = self.client.get("/api/v1/transactions/yearly-statistics/", {"year": 2026})
        self.assertEqual(response.status_code, 200)
        data = response.data["data"]
        self.assertEqual([row["month"] for row in data["months"]], list(range(12, 0, -1)))
        self.assertEqual([row["month_text"] for row in data["months"]], [f"2026-{month:02d}" for month in range(12, 0, -1)])
        self.assertEqual((data["total_income"], data["total_expense"], data["total_balance"]), ("650.00", "50.00", "600.00"))
        months = {row["month"]: row for row in data["months"]}
        self.assertEqual(months[11]["income"], "250.00")
        self.assertEqual(months[11]["expense"], "50.00")
        self.assertEqual(months[2]["balance"], "0.00")

    def test_empty_year_still_returns_twelve_descending_months(self):
        response = self.client.get("/api/v1/transactions/yearly-statistics/", {"year": 2024})
        self.assertEqual(response.status_code, 200)
        data = response.data["data"]
        self.assertEqual([row["month"] for row in data["months"]], list(range(12, 0, -1)))
        self.assertTrue(all(row["income"] == row["expense"] == row["balance"] == "0.00" for row in data["months"]))

    def test_invalid_dates_and_missing_auth_keep_original_error_behavior(self):
        response = self.client.get("/api/v1/transactions/trend/", {"start_date": "2026-11-30", "end_date": "2026-11-01"})
        self.assertEqual(response.status_code, 400)
        self.client.force_authenticate(user=None)
        for endpoint in ("trend", "yearly-statistics"):
            self.assertEqual(self.client.get(f"/api/v1/transactions/{endpoint}/").status_code, 401)
