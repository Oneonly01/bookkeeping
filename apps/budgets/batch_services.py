"""预算批量启停、删除，复用已有Service并保持逻辑删除。"""
from django.db import transaction
from common.utils.batch import lock_batch_records, execute_batch_records
from .models import Budget
from .services import BudgetService


class BudgetBatchService:
    @staticmethod
    @transaction.atomic
    def status(user, data):
        records = lock_batch_records(Budget, user, data["ids"], is_deleted=False)
        return execute_batch_records(records, lambda row: BudgetService.update_budget(
            user, row.id, {"is_active": data["action"] == "enable"},
        ))

    @staticmethod
    @transaction.atomic
    def delete(user, data):
        records = lock_batch_records(Budget, user, data["ids"], is_deleted=False)
        return execute_batch_records(records, lambda row: BudgetService.delete_budget(user, row.id))
