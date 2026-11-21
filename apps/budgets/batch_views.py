"""预算批量操作入口。"""
from common.utils.batch import BatchAPIView, BatchIDsSerializer
from .batch_serializers import BudgetBatchStatusSerializer
from .batch_services import BudgetBatchService


class BudgetBatchStatusView(BatchAPIView):
    serializer_class = BudgetBatchStatusSerializer
    service = staticmethod(BudgetBatchService.status)


class BudgetBatchDeleteView(BatchAPIView):
    serializer_class = BatchIDsSerializer
    service = staticmethod(BudgetBatchService.delete)
