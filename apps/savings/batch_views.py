"""存钱罐批量暂停/恢复接口。"""
from common.utils.batch import BatchAPIView
from .batch_serializers import SavingsBatchStatusSerializer
from .batch_services import SavingsBatchService


class SavingsBatchStatusView(BatchAPIView):
    serializer_class = SavingsBatchStatusSerializer
    service = staticmethod(SavingsBatchService.status)
