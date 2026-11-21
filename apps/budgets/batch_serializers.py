"""预算批量状态参数。"""
from rest_framework import serializers
from common.utils.batch import BatchIDsSerializer


class BudgetBatchStatusSerializer(BatchIDsSerializer):
    action = serializers.ChoiceField(choices=("enable", "disable"))
