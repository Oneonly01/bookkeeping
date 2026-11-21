"""账单批量操作请求参数，不允许批量修改金额、账户或交易时间。"""
from rest_framework import serializers

from common.utils.batch import BatchIDsSerializer, BatchPositiveIDField
from .serializers import TransactionRestoreSerializer


class RestoreOverrideSerializer(TransactionRestoreSerializer):
    # 每条已删除账单可分别指定替代账户、分类，便于处理混合收支记录。
    id = BatchPositiveIDField(min_value=1)


class TransactionBatchRestoreSerializer(BatchIDsSerializer):
    overrides = RestoreOverrideSerializer(many=True, required=False, max_length=100)

    def validate(self, attrs):
        overrides = attrs.get("overrides", [])
        ids = [item["id"] for item in overrides]
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError("替代关联中存在重复账单ID")
        if not set(ids).issubset(attrs["ids"]):
            raise serializers.ValidationError("替代关联的账单ID必须包含在ids中")
        return attrs


class TransactionBatchCategorySerializer(BatchIDsSerializer):
    category_id = BatchPositiveIDField(min_value=1)


class TransactionBatchTagsSerializer(BatchIDsSerializer):
    # add追加并保留原标签，remove只移除指定标签，不提供隐式覆盖操作。
    action = serializers.ChoiceField(choices=("add", "remove"))
    tag_ids = serializers.ListField(
        child=BatchPositiveIDField(min_value=1), allow_empty=False, max_length=100,
    )

    def validate_tag_ids(self, value):
        return sorted(set(value))
