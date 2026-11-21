"""账户批量启停参数，不接受批量设置默认账户或修改余额。"""
from rest_framework import serializers
from common.utils.batch import BatchIDsSerializer


class AccountBatchStatusSerializer(BatchIDsSerializer):
    action = serializers.ChoiceField(choices=("enable", "disable"))
