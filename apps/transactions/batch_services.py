"""账单批量服务：整批事务、归属校验、固定锁顺序及原有余额规则。"""
from django.db import transaction
from django.db.models import Q

from apps.categories.models import Category
from apps.dashboard.asset_services import AssetSnapshotService
from apps.preferences.services import PreferenceService
from apps.tags.models import Tag
from common.exceptions import BusinessException
from common.utils.batch import lock_batch_records, execute_batch_records
from .models import Transaction
from .services import TransactionService


class TransactionBatchService:
    @staticmethod
    @transaction.atomic
    def delete(user, data):
        # 先锁用户并结转快照，再锁账单；复用单笔删除回退余额，禁止直接批量改status。
        AssetSnapshotService.prepare_user(user)
        records = lock_batch_records(Transaction, user, data["ids"], status=Transaction.Status.NORMAL)
        return execute_batch_records(records, lambda row: TransactionService.delete_transaction(user, row.id))

    @staticmethod
    @transaction.atomic
    def restore(user, data):
        AssetSnapshotService.prepare_user(user)
        records = lock_batch_records(Transaction, user, data["ids"], status=Transaction.Status.DELETED)
        overrides = {item["id"]: {key: value for key, value in item.items() if key != "id"}
                     for item in data.get("overrides", [])}
        # 按ID顺序逐条检查余额，某笔不足即整批回滚；不会先将其它收入挪到前面抵扣。
        return execute_batch_records(records, lambda row: TransactionService.restore_transaction(
            user, row.id, overrides.get(row.id, {}),
        ))

    @staticmethod
    @transaction.atomic
    def category(user, data):
        PreferenceService.lock_user(user)
        records = lock_batch_records(Transaction, user, data["ids"], status=Transaction.Status.NORMAL)
        category = Category.objects.select_for_update().filter(
            Q(user=user, is_system=False) | Q(user__isnull=True, is_system=True),
            id=data["category_id"], is_deleted=False, is_active=True,
        ).first()
        if category is None:
            raise BusinessException("分类不存在或不可用，整批未执行")

        def update(row):
            if row.transaction_type != category.category_type:
                raise BusinessException("分类类型与账单类型不一致")
            # 仅修改分类与更新时间，不重复回退/扣减账户余额，不改变其它账单字段。
            row.category = category
            row.save(update_fields=["category", "updated_at"])

        return execute_batch_records(records, update)

    @staticmethod
    @transaction.atomic
    def tags(user, data):
        PreferenceService.lock_user(user)
        records = lock_batch_records(Transaction, user, data["ids"], status=Transaction.Status.NORMAL)
        tags = lock_batch_records(Tag, user, data["tag_ids"], is_deleted=False)

        def update(row):
            if data["action"] == "add":
                row.tags.add(*tags)
            else:
                row.tags.remove(*tags)
            row.save(update_fields=["updated_at"])

        return execute_batch_records(records, update)
