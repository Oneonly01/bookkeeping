"""商品批量启停、逻辑删除，不删除价格历史，不修改价格或资金数据。"""
from django.db import transaction
from common.utils.batch import lock_batch_records, execute_batch_records
from .models import Product
from .services import ProductService


class ProductBatchService:
    @staticmethod
    @transaction.atomic
    def status(user, data):
        records = lock_batch_records(Product, user, data["ids"], is_deleted=False)
        return execute_batch_records(records, lambda row: ProductService.update_product(
            user, row.id, {"is_active": data["action"] == "enable"},
        ))

    @staticmethod
    @transaction.atomic
    def delete(user, data):
        records = lock_batch_records(Product, user, data["ids"], is_deleted=False)
        return execute_batch_records(records, lambda row: ProductService.delete_product(user, row.id))
