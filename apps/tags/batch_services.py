"""标签批量逻辑删除，历史账单和周期模板的标签关系继续保留。"""
from django.db import transaction
from common.utils.batch import lock_batch_records, execute_batch_records
from .models import Tag
from .services import TagService


class TagBatchService:
    @staticmethod
    @transaction.atomic
    def delete(user, data):
        records = lock_batch_records(Tag, user, data["ids"], is_deleted=False)
        return execute_batch_records(records, lambda row: TagService.delete_tag(user, row.id))
