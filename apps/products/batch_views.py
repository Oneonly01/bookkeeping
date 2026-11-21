"""商品批量接口与单条接口独立，原价格历史查询接口继续保留。"""
from common.utils.batch import BatchAPIView, BatchIDsSerializer
from .batch_serializers import ProductBatchStatusSerializer
from .batch_services import ProductBatchService


class ProductBatchStatusView(BatchAPIView):
    serializer_class = ProductBatchStatusSerializer
    service = staticmethod(ProductBatchService.status)


class ProductBatchDeleteView(BatchAPIView):
    serializer_class = BatchIDsSerializer
    service = staticmethod(ProductBatchService.delete)
