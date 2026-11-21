from django.contrib.auth import (
    get_user_model,
)
from django.db import transaction

from common.exceptions import (
    BusinessException,
)
from common.utils.verification_code import (
    VerificationCodeService,
)

from .password_reset_contact import PasswordResetContactSerializer

User = get_user_model()


class PasswordResetService:
    """
    找回密码业务服务。
    """

    @staticmethod
    def find_user(account=None, phone=None, email=None):
        """按绑定手机号或邮箱查询；两项同时传入时必须匹配同一个用户。"""
        contact = PasswordResetContactSerializer(data={
            key: value for key, value in {"account": account, "phone": phone, "email": email}.items()
            if value is not None
        })
        contact.is_valid(raise_exception=True)
        data = contact.validated_data
        filters = {}
        if data.get("phone"):
            filters["profile__phone"] = data["phone"]
        if data.get("email"):
            filters["email__iexact"] = data["email"]
        # 使用交集，不允许两个联系方式分别属于不同用户时任意选择其一。
        users = list(User.objects.filter(**filters)[:2])
        if len(users) > 1:
            raise BusinessException("邮箱信息存在冲突，请使用绑定手机号找回")
        if not users:
            raise BusinessException("未找到匹配的手机号或邮箱")
        user = users[0]
        if not user.is_active:
            raise BusinessException("当前用户已被禁用")
        return user

    @classmethod
    def send_code(
        cls,
        account=None, phone=None, email=None,
    ):
        """
        生成并保存找回密码验证码。
        """

        user = cls.find_user(account=account, phone=phone, email=email)

        # 生成验证码。
        code = VerificationCodeService.generate_code()

        # 保存到 Redis。
        (
            VerificationCodeService.save_code(
                user_id=user.id,
                code=code,
            )
        )

        return user, code

    @classmethod
    def verify_code(
        cls,
        account=None,
        code=None, phone=None, email=None,
    ):
        """
        验证找回密码验证码。

        成功后生成一次性 reset_token。
        """

        user = cls.find_user(account=account, phone=phone, email=email)

        valid = VerificationCodeService.verify_code(
            user_id=user.id,
            code=code,
        )

        if not valid:
            raise BusinessException("验证码错误或已过期")

        reset_token = VerificationCodeService.create_reset_token(
            user_id=user.id,
        )

        return reset_token

    @staticmethod
    @transaction.atomic
    def reset_password(
        reset_token: str,
        new_password: str,
    ):
        """
        重置用户密码。
        """

        user_id = VerificationCodeService.get_reset_user_id(reset_token)

        if user_id is None:
            raise BusinessException("重置凭证无效或已过期")

        # 锁定用户。
        user = (
            User.objects.select_for_update()
            .filter(
                id=user_id,
                is_active=True,
            )
            .first()
        )

        if user is None:
            raise BusinessException("用户不存在或已禁用")

        # Django set_password 会进行密码哈希。
        user.set_password(new_password)

        user.save(
            update_fields=[
                "password",
            ]
        )

        # Token 一次性使用。
        (VerificationCodeService.delete_reset_token(reset_token))

        return user
