from .batch_views import (
    SavingsBatchStatusView,
)

from django.urls import path

from .views import (
    SavingsGoalDepositView,
    SavingsGoalDetailView,
    SavingsGoalListCreateView,
    SavingsGoalPauseView,
    SavingsGoalRecordListView,
    SavingsGoalResumeView,
    SavingsGoalWithdrawView,
    SavingsSummaryView,
)

urlpatterns = [
    # 批量入口独立于单条接口，每批最多100条，整批成功或回滚。
    path("goals/batch-status/", SavingsBatchStatusView.as_view(), name="savings-batch-status"),
    # ==========================================
    # 储蓄目标列表 / 创建
    # ==========================================
    # GET：
    # 查询储蓄目标列表。
    #
    # POST：
    # 创建储蓄目标。
    path(
        "goals/",
        SavingsGoalListCreateView.as_view(),
        name="savings-goal-list-create",
    ),
    # ==========================================
    # 存入资金
    # ==========================================
    path(
        "goals/<int:goal_id>/deposit/",
        SavingsGoalDepositView.as_view(),
        name="savings-goal-deposit",
    ),
    # ==========================================
    # 取出资金
    # ==========================================
    path(
        "goals/<int:goal_id>/withdraw/",
        SavingsGoalWithdrawView.as_view(),
        name="savings-goal-withdraw",
    ),
    # ==========================================
    # 储蓄流水
    # ==========================================
    path(
        "goals/<int:goal_id>/records/",
        SavingsGoalRecordListView.as_view(),
        name="savings-goal-record-list",
    ),
    # ==========================================
    # 详情 / 修改 / 删除
    # ==========================================
    path(
        "goals/<int:goal_id>/",
        SavingsGoalDetailView.as_view(),
        name="savings-goal-detail",
    ),
    # ==========================================
    # 暂停储蓄目标
    # ==========================================
    path(
        "goals/<int:goal_id>/pause/",
        SavingsGoalPauseView.as_view(),
        name="savings-goal-pause",
    ),
    # ==========================================
    # 恢复储蓄目标
    # ==========================================
    path(
        "goals/<int:goal_id>/resume/",
        SavingsGoalResumeView.as_view(),
        name="savings-goal-resume",
    ),
    # ==========================================
    # 储蓄汇总
    # ==========================================
    path(
        "summary/",
        SavingsSummaryView.as_view(),
        name="savings-summary",
    ),
]
