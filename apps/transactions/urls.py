from .recurring_batch_views import (
    RecurringBatchRunView,
)

from .recurring_batch_views import (
    RecurringBatchStatusView,
    RecurringBatchDeleteView,
)

from .batch_views import (
    TransactionBatchDeleteView,
    TransactionBatchRestoreView,
    TransactionBatchCategoryView,
    TransactionBatchTagsView,
)

from django.urls import path

from .views import (
    TransactionCategoryStatisticsView,
    TransactionDetailView,
    TransactionImageDeleteView,
    TransactionImageUploadView,
    TransactionListCreateView,
    TransactionMonthlyStatisticsView,
    TransactionSummaryView,
    TransactionTrendView,
    TransactionYearlyStatisticsView,
    TransactionExportView,
    TransactionRecycleBinView,
    TransactionRestoreView,
)

from .recurring_views import (
    RecurringExecutionListView,
    RecurringTransactionDetailView,
    RecurringTransactionListCreateView,
    RecurringTransactionRunView,
)

app_name = "transactions"


urlpatterns = [
    # 批量入口独立于单条接口，每批最多100条，整批成功或回滚。
    path("recurring/batch-run/", RecurringBatchRunView.as_view(), name="recurring-batch-run"),
    # 批量入口独立于单条接口，每批最多100条，整批成功或回滚。
    path("recurring/batch-status/", RecurringBatchStatusView.as_view(), name="recurring-batch-status"),
    path("recurring/batch-delete/", RecurringBatchDeleteView.as_view(), name="recurring-batch-delete"),
    # 批量入口独立于单条接口，每批最多100条，整批成功或回滚。
    path("batch-delete/", TransactionBatchDeleteView.as_view(), name="transaction-batch-delete"),
    path("batch-restore/", TransactionBatchRestoreView.as_view(), name="transaction-batch-restore"),
    path("batch-category/", TransactionBatchCategoryView.as_view(), name="transaction-batch-category"),
    path("batch-tags/", TransactionBatchTagsView.as_view(), name="transaction-batch-tags"),
    # ==========================================
    # 周期账单模板 / 执行记录 / 手动执行
    # ==========================================
    path("recurring/", RecurringTransactionListCreateView.as_view(), name="recurring-list-create"),
    path("recurring/<int:template_id>/", RecurringTransactionDetailView.as_view(), name="recurring-detail"),
    path("recurring/<int:template_id>/run/", RecurringTransactionRunView.as_view(), name="recurring-run"),
    path("recurring/<int:template_id>/executions/", RecurringExecutionListView.as_view(), name="recurring-executions"),
    # ==========================================
    # 导出 / 回收站 / 账单恢复
    # ==========================================
    # GET export/：下载筛选后的全部正常账单CSV。
    # GET recycle-bin/：查看当前用户已删除账单。
    # POST {id}/restore/：恢复账单并重新校验余额。
    path("export/", TransactionExportView.as_view(), name="transaction-export"),
    path("recycle-bin/", TransactionRecycleBinView.as_view(), name="transaction-recycle-bin"),
    path("<int:transaction_id>/restore/", TransactionRestoreView.as_view(), name="transaction-restore"),
    # ==========================================
    # 账单列表 / 新增账单
    # ==========================================
    # GET：
    # 获取当前用户账单列表，
    # 支持类型、账户、分类、日期、关键字筛选和分页。
    #
    # POST：
    # 新增一笔收入或支出账单。
    path(
        "",
        TransactionListCreateView.as_view(),
        name="transaction-list-create",
    ),
    # ==========================================
    # 账单汇总统计
    # ==========================================
    # GET：
    # 获取指定时间范围内的：
    # 1. 总收入；
    # 2. 总支出；
    # 3. 结余；
    # 4. 收入笔数；
    # 5. 支出笔数；
    # 6. 总账单数。
    path(
        "summary/",
        TransactionSummaryView.as_view(),
        name="transaction-summary",
    ),
    # ==========================================
    # 账单趋势统计
    # ==========================================
    # GET：
    # 按日期统计：
    # 1. 每日收入；
    # 2. 每日支出；
    # 3. 每日结余。
    #
    # 后续主要用于统计页折线图。
    path(
        "trend/",
        TransactionTrendView.as_view(),
        name="transaction-trend",
    ),
    # ==========================================
    # 分类统计
    # ==========================================
    # GET：
    # 按收入或支出分类统计：
    # 1. 分类金额；
    # 2. 分类账单数量；
    # 3. 分类金额占比。
    #
    # 后续主要用于饼图和分类排行。
    path(
        "category-statistics/",
        TransactionCategoryStatisticsView.as_view(),
        name="transaction-category-statistics",
    ),
    # ==========================================
    # 单笔账单详情 / 修改 / 删除
    # ==========================================
    # GET：
    # 获取指定账单详情。
    #
    # PUT：
    # 修改指定账单，并同步处理账户余额。
    #
    # DELETE：
    # 逻辑删除账单，并恢复对应账户余额。
    path(
        "<int:transaction_id>/",
        TransactionDetailView.as_view(),
        name="transaction-detail",
    ),
    # ==========================================
    # 月度收支统计
    # ==========================================
    # GET：
    # 获取：
    # 1. 本月收入；
    # 2. 本月支出；
    # 3. 本月结余；
    # 4. 上月收入；
    # 5. 上月支出；
    # 6. 上月结余；
    # 7. 收入环比；
    # 8. 支出环比。
    path(
        "monthly-statistics/",
        TransactionMonthlyStatisticsView.as_view(),
        name="transaction-monthly-statistics",
    ),
    # ==========================================
    # 年度收支统计
    # ==========================================
    # GET：
    # 按 1～12 月统计指定年份：
    # 1. 收入；
    # 2. 支出；
    # 3. 结余；
    # 4. 全年汇总。
    path(
        "yearly-statistics/",
        TransactionYearlyStatisticsView.as_view(),
        name="transaction-yearly-statistics",
    ),
    # ==========================================
    # 账单图片列表 / 上传
    # ==========================================
    # GET：
    # 获取指定账单下的全部图片列表。
    #
    # POST：
    # 为指定账单上传一张图片。
    #
    # 说明：
    # 1. 账单必须属于当前用户；
    # 2. 图片仅允许 JPG、JPEG、PNG、WEBP；
    # 3. 单张图片大小不能超过 5MB。
    path(
        "<int:transaction_id>/images/",
        TransactionImageUploadView.as_view(),
        name="transaction-image-upload",
    ),
    # ==========================================
    # 删除账单图片
    # ==========================================
    # DELETE：
    # 删除指定账单下的指定图片。
    #
    # 说明：
    # 1. 账单必须属于当前用户；
    # 2. 图片必须属于该账单；
    # 3. 图片必须属于当前用户；
    # 4. 删除数据库记录的同时删除实际图片文件。
    path(
        "<int:transaction_id>/images/<int:image_id>/",
        TransactionImageDeleteView.as_view(),
        name="transaction-image-delete",
    ),
]
