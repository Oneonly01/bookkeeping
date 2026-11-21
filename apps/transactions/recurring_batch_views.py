"""周期模板批量启停、删除与执行入口。"""
from common.utils.batch import BatchAPIView, BatchIDsSerializer
from .recurring_batch_serializers import RecurringBatchStatusSerializer, RecurringBatchRunSerializer
from .recurring_batch_services import RecurringBatchService


class RecurringBatchStatusView(BatchAPIView):
    serializer_class = RecurringBatchStatusSerializer
    service = staticmethod(RecurringBatchService.status)


class RecurringBatchDeleteView(BatchAPIView):
    serializer_class = BatchIDsSerializer
    service = staticmethod(RecurringBatchService.delete)


class RecurringBatchRunView(BatchAPIView):
    """补记所选模板到期周期，整批最多生成100笔，失败整批回滚。"""

    serializer_class = RecurringBatchRunSerializer
    service = staticmethod(RecurringBatchService.run)
