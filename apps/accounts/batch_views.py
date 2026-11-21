"""账户批量启用/停用入口，复用统一请求键、参数及结果约定。"""
from common.utils.batch import BatchAPIView, BatchIDsSerializer
from .batch_serializers import AccountBatchStatusSerializer
from .batch_services import AccountBatchService


class AccountBatchStatusView(BatchAPIView):
    serializer_class = AccountBatchStatusSerializer
    service = staticmethod(AccountBatchService.status)


class AccountBatchDeleteView(BatchAPIView):
    """只删除本人余额为零的账户，保留历史资金记录。"""

    serializer_class = BatchIDsSerializer
    service = staticmethod(AccountBatchService.delete)
