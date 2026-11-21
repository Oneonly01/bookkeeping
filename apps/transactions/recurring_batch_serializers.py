"""周期模板批量启停参数，不接受批量执行或修改计划日期。"""
from rest_framework import serializers
from common.utils.batch import BatchIDsSerializer


class RecurringBatchStatusSerializer(BatchIDsSerializer):
    action = serializers.ChoiceField(choices=("enable", "disable"))


class RecurringBatchRunSerializer(BatchIDsSerializer):
    # 限制整批生成账单总数，而不是给每个模板各分配100笔。
    limit = serializers.IntegerField(min_value=1, max_value=100, required=False, default=100)
