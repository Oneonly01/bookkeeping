"""自定义分类批量启停参数，删除复用通用ID数组参数。"""
from rest_framework import serializers
from common.utils.batch import BatchIDsSerializer


class CategoryBatchStatusSerializer(BatchIDsSerializer):
    action = serializers.ChoiceField(choices=("enable", "disable"))
