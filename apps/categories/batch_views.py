"""自定义分类批量启停、删除入口，沿用第一批请求键和事务响应约定。"""
from common.utils.batch import BatchAPIView, BatchIDsSerializer
from .batch_serializers import CategoryBatchStatusSerializer
from .batch_services import CategoryBatchService


class CategoryBatchStatusView(BatchAPIView):
    serializer_class = CategoryBatchStatusSerializer
    service = staticmethod(CategoryBatchService.status)


class CategoryBatchDeleteView(BatchAPIView):
    serializer_class = BatchIDsSerializer
    service = staticmethod(CategoryBatchService.delete)
