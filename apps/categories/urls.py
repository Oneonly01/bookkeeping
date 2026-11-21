from .batch_views import (
    CategoryBatchStatusView,
    CategoryBatchDeleteView,
)

from django.urls import path

from .views import CategoryDetailView, CategoryListCreateView

app_name = "categories"


urlpatterns = [
    # 批量入口独立于单条接口，每批最多100条，整批成功或回滚。
    path("batch-status/", CategoryBatchStatusView.as_view(), name="category-batch-status"),
    path("batch-delete/", CategoryBatchDeleteView.as_view(), name="category-batch-delete"),
    # 分类列表 / 新增。
    path(
        "",
        CategoryListCreateView.as_view(),
        name="category-list-create",
    ),
    # 分类详情 / 修改 / 删除。
    path(
        "<int:category_id>/",
        CategoryDetailView.as_view(),
        name="category-detail",
    ),
]
