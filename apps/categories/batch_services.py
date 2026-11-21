"""自定义分类批量管理，不修改历史账单或账户余额。"""
from django.db import transaction
from common.utils.batch import lock_batch_records, execute_batch_records
from .models import Category


class CategoryBatchService:
    @staticmethod
    @transaction.atomic
    def status(user, data):
        # 系统分类一律排除；客户端即使猜到系统或其他用户ID也不能修改。
        records = lock_batch_records(Category, user, data["ids"], is_system=False, is_deleted=False)

        def update(row):
            # 使用已锁定行，只更新状态，避免覆盖并发修改的名称、颜色、类型等字段。
            row.is_active = data["action"] == "enable"
            row.save(update_fields=["is_active", "updated_at"])

        return execute_batch_records(records, update)

    @staticmethod
    @transaction.atomic
    def delete(user, data):
        records = lock_batch_records(Category, user, data["ids"], is_system=False, is_deleted=False)

        def remove(row):
            # 与单条删除规则一致：逻辑删除并停用，不清空历史账单/预算/模板的分类外键。
            row.is_deleted = True
            row.is_active = False
            row.save(update_fields=["is_deleted", "is_active", "updated_at"])

        return execute_batch_records(records, remove)
