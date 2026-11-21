"""批量接口的参数、权限边界和响应约定；具体业务仍由各模块负责。"""
from rest_framework import serializers
from rest_framework.views import APIView

from common.exceptions import BusinessException
from common.response import ApiResponse
from common.utils.idempotency import idempotent_request


class BatchPositiveIDField(serializers.IntegerField):
    """拒绝将JSON布尔值当作数字ID。"""

    def to_internal_value(self, data):
        if isinstance(data, bool):
            self.fail("invalid")
        return super().to_internal_value(data)


class BatchIDsSerializer(serializers.Serializer):
    """先限制提交数量，再去重；不支持用筛选条件隐式操作全部记录。"""

    ids = serializers.ListField(
        child=BatchPositiveIDField(min_value=1),
        allow_empty=False,
        max_length=100,
        error_messages={"empty": "请至少选择一条记录", "max_length": "每批最多提交100条记录"},
    )

    def validate_ids(self, value):
        # 所有批量操作统一按ID升序加锁、执行，避免客户端顺序引起锁顺序差异。
        return sorted(set(value))


def lock_batch_records(model, user, ids, **conditions):
    """只锁当前用户指定状态的记录；缺失、越权、状态失效均整批拒绝。"""
    records = list(model.objects.select_for_update().filter(
        user=user, id__in=ids, **conditions,
    ).order_by("id"))
    missing = sorted(set(ids) - {record.id for record in records})
    if missing:
        raise BusinessException(f"记录ID {missing} 不存在、无权操作或状态不符合要求，整批未执行")
    return records


def execute_batch_records(records, operation):
    """上层必须开启整批事务；任一条业务失败时附带ID并向外抛出以触发回滚。"""
    for record in records:
        try:
            operation(record)
        except BusinessException as exc:
            raise BusinessException(f"记录ID {record.id}：{exc.detail}，整批已回滚") from exc
    return {"count": len(records), "ids": [record.id for record in records]}


class BatchAPIView(APIView):
    """批量写操作统一要求请求键；原接口的可选请求键规则不变。"""

    @idempotent_request
    def post(self, request):
        if not request.headers.get("Idempotency-Key"):
            raise BusinessException("批量操作必须提供Idempotency-Key请求头")
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = type(self).service(request.user, serializer.validated_data)
        return ApiResponse.success(message="批量操作成功", data=result)
