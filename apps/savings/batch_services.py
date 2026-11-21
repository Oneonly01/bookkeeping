"""复用单个存钱罐暂停/恢复规则，任一目标失败时整批回滚。"""
from django.db import transaction
from common.utils.batch import lock_batch_records, execute_batch_records
from .models import SavingsGoal
from .services import SavingsGoalService


class SavingsBatchService:
    @staticmethod
    @transaction.atomic
    def status(user, data):
        records = lock_batch_records(SavingsGoal, user, data["ids"], is_deleted=False)
        operation = SavingsGoalService.pause_goal if data["action"] == "pause" else SavingsGoalService.resume_goal
        # 完成、重复暂停、非暂停恢复等限制与原接口一致；逾期标记继续动态计算。
        return execute_batch_records(records, lambda row: operation(user, row.id))
