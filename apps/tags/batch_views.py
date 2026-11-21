"""标签批量删除入口。"""
from common.utils.batch import BatchAPIView, BatchIDsSerializer
from .batch_services import TagBatchService


class TagBatchDeleteView(BatchAPIView):
    serializer_class = BatchIDsSerializer
    service = staticmethod(TagBatchService.delete)
