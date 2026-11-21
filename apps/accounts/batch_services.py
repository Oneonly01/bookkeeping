"""账户批量启停、删除：状态、默认偏好、资产快照在同一事务内处理。"""
from decimal import Decimal
from django.db import transaction
from common.exceptions import BusinessException

from apps.dashboard.asset_services import AssetSnapshotService
from apps.preferences.services import PreferenceService
from common.utils.batch import lock_batch_records, execute_batch_records
from .models import Account


class AccountBatchService:
    @staticmethod
    @transaction.atomic
    def status(user, data):
        # 与单个账户修改一致：先锁用户并结转快照，再修改启用状态。
        # 停用账户会退出当前资产汇总，但不改变账户保存的余额。
        AssetSnapshotService.prepare_user(user)
        records = lock_batch_records(Account, user, data["ids"], is_deleted=False)

        def update(row):
            row.is_active = data["action"] == "enable"
            # 已停用账户不能作为默认；重新启用不会自动恢复其默认标记。
            if not row.is_active:
                row.is_default = False
            # 使用已加锁行并仅保存状态，避免覆盖余额、名称、类型等并发变化。
            row.save(update_fields=["is_active", "is_default", "updated_at"])

        result = execute_batch_records(records, update)

        # 初始化偏好时继承原有货币规则；随后用加锁当前读确定有效默认账户。
        # MySQL默认隔离级别下，不能依赖请求早期普通查询建立的旧读视图。
        preference = PreferenceService.get_or_create_preference(user)
        default = Account.objects.select_for_update().filter(
            user=user, is_deleted=False, is_active=True, is_default=True,
        ).order_by("id").first()
        preference.default_account = default
        preference.save(update_fields=["default_account", "updated_at"])
        return result


    @staticmethod
    @transaction.atomic
    def delete(user, data):
        """余额全为零才整批逻辑删除，默认账户在全部删除后只选择一次。"""
        AssetSnapshotService.prepare_user(user)
        records = lock_batch_records(Account, user, data["ids"], is_deleted=False)
        nonzero = [row.id for row in records if row.balance != Decimal("0.00")]
        if nonzero:
            raise BusinessException(f"账户ID {nonzero} 余额不为0，整批未删除")
        deleted_default = any(row.is_default for row in records)

        def remove(row):
            # 不修改历史账单、转账、校准记录或余额，只标记删除、停用并清除默认。
            row.is_deleted = True
            row.is_active = False
            row.is_default = False
            row.save(update_fields=["is_deleted", "is_active", "is_default", "updated_at"])

        result = execute_batch_records(records, remove)
        # 所有选中账户都已删除后才选新默认，明确排除本批ID。
        # 不反复调用单条删除，避免将即将删除的账户临时选为默认。
        remaining = Account.objects.select_for_update().filter(
            user=user, is_deleted=False, is_active=True,
        ).exclude(id__in=data["ids"])
        default = remaining.filter(is_default=True).order_by("id").first()
        if deleted_default and default is None:
            default = remaining.order_by("sort_order", "id").first()
            if default is not None:
                default.is_default = True
                default.save(update_fields=["is_default", "updated_at"])
        preference = PreferenceService.get_or_create_preference(user)
        # 用已加锁的当前数据同步，保留货币、主题等其它偏好。
        preference.default_account = default
        preference.save(update_fields=["default_account", "updated_at"])
        return result
