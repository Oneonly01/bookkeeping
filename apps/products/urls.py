from .batch_views import (
    ProductBatchStatusView,
    ProductBatchDeleteView,
)

from django.urls import path

from .views import (
    ProductDetailView,
    ProductListCreateView,
    ProductPriceRecordListCreateView,
)

urlpatterns = [
    # 批量入口独立于单条接口，每批最多100条，整批成功或回滚。
    path("batch-status/", ProductBatchStatusView.as_view(), name="product-batch-status"),
    path("batch-delete/", ProductBatchDeleteView.as_view(), name="product-batch-delete"),
    # ==========================================
    # 商品列表 / 新增
    # ==========================================
    path(
        "",
        ProductListCreateView.as_view(),
        name="product-list-create",
    ),
    # ==========================================
    # 商品详情 / 修改 / 删除
    # ==========================================
    path(
        "<int:product_id>/",
        ProductDetailView.as_view(),
        name="product-detail",
    ),
    # ==========================================
    # 商品价格历史 / 新增价格记录
    # ==========================================
    path(
        "<int:product_id>/prices/",
        ProductPriceRecordListCreateView.as_view(),
        name="product-price-list-create",
    ),
]
