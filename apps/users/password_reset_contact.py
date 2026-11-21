"""找回密码只允许绑定手机号或邮箱，至少填写一项，不按用户名查询。"""
import re
from rest_framework import serializers


class PasswordResetContactSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=11, required=False, allow_blank=True)
    email = serializers.EmailField(max_length=254, required=False, allow_blank=True)
    # 兼容已接入客户端的account字段，但只接受手机号或邮箱，不再接受用户名。
    account = serializers.CharField(max_length=254, required=False, allow_blank=True, write_only=True)

    def validate_phone(self, value):
        if value and not re.fullmatch(r"1[0-9]{10}", value):
            raise serializers.ValidationError("请输入正确的11位手机号")
        return value

    def validate(self, attrs):
        account = attrs.pop("account", "")
        phone, email = attrs.get("phone", ""), attrs.get("email", "")
        if account:
            if phone or email:
                raise serializers.ValidationError("请使用phone/email参数，勿与account混合提交")
            if re.fullmatch(r"1[0-9]{10}", account):
                phone = account
            else:
                try:
                    email = serializers.EmailField(max_length=254).run_validation(account)
                except serializers.ValidationError:
                    raise serializers.ValidationError("请输入手机号或邮箱，不支持用户名找回")
        if not phone and not email:
            raise serializers.ValidationError("手机号或邮箱至少填写一项")
        if phone:
            attrs["phone"] = phone
        else:
            attrs.pop("phone", None)
        if email:
            attrs["email"] = email.lower()
        else:
            attrs.pop("email", None)
        return attrs
