"""周期模板批量管理，状态管理与到期批量执行；状态管理不生成账单。"""
from django.db import transaction
from django.utils import timezone
from common.exceptions import BusinessException
from common.utils.batch import lock_batch_records, execute_batch_records
from .models import RecurringTransaction
from .recurring_services import RecurringTransactionService


class RecurringBatchService:
    @staticmethod
    @transaction.atomic
    def status(user, data):
        # 与执行入口一致，先锁模板；批量按ID升序持锁，防止与执行操作交错修改计划。
        records = lock_batch_records(RecurringTransaction, user, data["ids"], is_deleted=False)

        def update(row):
            if data["action"] == "disable":
                # 关联账户/分类/标签失效也必须允许停止计划，避免无法停用坏模板。
                # 不修改next_date、计划参数、已生成账单或历史错误信息。
                row.is_active = False
                row.save(update_fields=["is_active", "updated_at"])
                return
            if row.end_date and row.next_date > row.end_date:
                # 不将已结束计划静默保存成停用状态后向客户端报告启用成功。
                raise BusinessException("计划已结束，请先调整结束日期再启用")
            # 启用复用原服务：检查本人有效账户、同类型分类、有效标签。
            # 不重置next_date，暂停期间的到期周期会在之后执行时补记。
            RecurringTransactionService.update_template(user, row.id, {"is_active": True})

        return execute_batch_records(records, update)

    @staticmethod
    @transaction.atomic
    def delete(user, data):
        records = lock_batch_records(RecurringTransaction, user, data["ids"], is_deleted=False)
        return execute_batch_records(records, lambda row: RecurringTransactionService.delete_template(user, row.id))


    @staticmethod
    @transaction.atomic
    def run(user, data):
        """按模板ID升序补记到期周期，达到整批上限后保留剩余周期等待下次请求。"""
        # 与单模板执行保持模板->用户->账户的锁顺序。
        # 先验证并锁定所有模板，越权/删除模板不能造成部分补记。
        records = lock_batch_records(RecurringTransaction, user, data["ids"], is_deleted=False)
        today = timezone.localdate()
        remaining = data.get("limit", 100)
        created_ids = []
        results = []
        for row in records:
            if remaining == 0:
                # 未执行的暂停、未来或已结束模板不应被误报成仍有到期周期。
                due = row.is_active and row.next_date <= today and (
                    row.end_date is None or row.next_date <= row.end_date
                )
                results.append({"id": row.id, "created_ids": [], "more_due": due, "processed": False})
                continue
            try:
                result = RecurringTransactionService.execute_due(
                    user, row.id, as_of=today, limit=remaining,
                )
                # 原单模板服务支持先成功一部分再返回error；批量要求整批原子性，
                # 必须把该error重新抛出，使此前所有模板/周期/余额/快照一起回滚。
                if result["error"]:
                    raise BusinessException(result["error"])
            except BusinessException as exc:
                raise BusinessException(f"模板ID {row.id}：{exc.detail}，整批已回滚") from exc
            ids = result["created_ids"]
            created_ids.extend(ids)
            remaining -= len(ids)
            results.append({"id": row.id, "created_ids": ids, "more_due": result["more_due"], "processed": True})
        return {
            "count": len(records),
            "ids": [row.id for row in records],
            "created_count": len(created_ids),
            "created_ids": created_ids,
            "more_due": any(item["more_due"] for item in results),
            "results": results,
        }
