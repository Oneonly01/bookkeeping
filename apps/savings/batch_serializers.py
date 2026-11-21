"""存钱罐批量状态参数；不允许批量存取款或强制完成目标。"""
from rest_framework import serializers
from common.utils.batch import BatchIDsSerializer


class SavingsBatchStatusSerializer(BatchIDsSerializer):
    action = serializers.ChoiceField(choices=("pause", "resume"))
