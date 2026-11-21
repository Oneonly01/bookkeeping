"""账单批量入口与单笔接口分开，统一处理请求键和结果结构。"""
from common.utils.batch import BatchAPIView, BatchIDsSerializer
from .batch_serializers import (
    TransactionBatchRestoreSerializer,
    TransactionBatchCategorySerializer,
    TransactionBatchTagsSerializer,
)
from .batch_services import TransactionBatchService


class TransactionBatchDeleteView(BatchAPIView):
    serializer_class = BatchIDsSerializer
    service = staticmethod(TransactionBatchService.delete)


class TransactionBatchRestoreView(BatchAPIView):
    serializer_class = TransactionBatchRestoreSerializer
    service = staticmethod(TransactionBatchService.restore)


class TransactionBatchCategoryView(BatchAPIView):
    serializer_class = TransactionBatchCategorySerializer
    service = staticmethod(TransactionBatchService.category)


class TransactionBatchTagsView(BatchAPIView):
    serializer_class = TransactionBatchTagsSerializer
    service = staticmethod(TransactionBatchService.tags)
