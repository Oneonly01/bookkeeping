from string import punctuation
from uuid import uuid4

from django.contrib.auth import authenticate
from rest_framework import serializers

from apps.accounts.services import AccountService
from apps.users.models import UserProfile
from .login_captcha_service import LoginCaptchaService
from .password_reset_contact import PasswordResetContactSerializer
from common.exceptions import BusinessException
from rest_framework_simplejwt.exceptions import AuthenticationFailed, TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer as JWTTokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings as jwt_settings
from rest_framework_simplejwt.utils import get_md5_hash_password
from rest_framework_simplejwt.tokens import RefreshToken

# 导入 Django 官方密码强度校验器。
from django.contrib.auth.password_validation import validate_password

# 导入 Django 参数校验异常。
from django.core.exceptions import ValidationError as DjangoValidationError

# 导入 Django 内置用户模型获取方法。
from django.contrib.auth import get_user_model

# 导入数据库事务工具。
from django.db import transaction


class LoginSerializer(serializers.Serializer):
    """
    用户登录序列化器。

    职责：
    1. 校验账号和密码参数；
    2. 支持用户名或邮箱登录，继续通过username字段接收账号；
    3. 调用Django官方认证体系验证密码和用户状态；
    4. 返回验证成功的User对象。
    """

    # ==========================================
    # 登录账号 / 密码
    # ==========================================
    #
    # 保留username参数，原有客户端不需要更改字段名。
    # 账号可填写用户名或邮箱；邮箱最大长度为254。
    # ==========================================
    username = serializers.CharField(
        max_length=254,
        required=True,
        trim_whitespace=True,
        error_messages={
            "required": "请输入用户名或邮箱",
            "blank": "用户名或邮箱不能为空",
            "max_length": "登录账号长度不能超过254个字符",
        },
    )

    password = serializers.CharField(
        required=True,
        write_only=True,
        trim_whitespace=False,
        error_messages={
            "required": "请输入密码",
            "blank": "密码不能为空",
        },
    )

    # 图形验证码必须先于账号认证通过，独立于短信/邮箱找回密码验证码。
    captcha_id = serializers.UUIDField(required=True, write_only=True)
    captcha_code = serializers.CharField(
        min_length=4, max_length=4, required=True, write_only=True,
        trim_whitespace=True,
        error_messages={"required": "请输入图形验证码", "blank": "请输入图形验证码"},
    )

    def validate(self, attrs):
        """
        解析登录账号，并使用Django认证体系校验密码。

        同名用户名优先，避免邮箱形式的用户名被误识别成其他用户的邮箱。
        历史数据存在重复邮箱时拒绝邮箱登录，不任意选择一个账号。
        """
        # 错误答案、密码错误也消耗本张图，阻止重复尝试同一验证码。
        LoginCaptchaService.verify(attrs["captcha_id"], attrs["captcha_code"])
        account = attrs["username"]
        password = attrs["password"]
        login_username = account

        # ======================================
        # 优先匹配用户名，再按邮箱查找账号
        # ======================================
        if not User.objects.filter(username=account).exists():
            email_users = list(
                User.objects.filter(
                    email__iexact=account,
                ).only(
                    "username",
                )[:2]
            )

            if len(email_users) > 1:
                # 不向匿名调用方暴露邮箱对应的用户数量或账号信息。
                raise BusinessException("用户名或密码错误")

            if email_users:
                login_username = email_users[0].username

        # ======================================
        # 验证密码 / 用户状态
        # ======================================
        #
        # 只解析账号，不自行比较密码哈希；未知账号仍交给authenticate，
        # 由Django执行认证失败处理，禁止直接通过邮箱查询结果放行。
        # ======================================
        user = authenticate(
            username=login_username,
            password=password,
        )

        if user is None:
            raise BusinessException("用户名或密码错误")

        if not user.is_active:
            raise BusinessException("当前账号已被禁用")

        attrs["user"] = user
        return attrs


class RefreshTokenSerializer(serializers.Serializer):
    """
    Refresh Token 刷新序列化器。

    职责：
    1. 校验 refresh_token 是否传入；
    2. 校验 Refresh Token 是否有效；
    3. 生成新的 Access Token；
    4. 根据配置决定是否返回新的 Refresh Token。
    """

    refresh_token = serializers.CharField(
        required=True,
        trim_whitespace=True,
        error_messages={
            "required": "请提供 Refresh Token",
            "blank": "Refresh Token 不能为空",
        },
    )

    def validate(self, attrs):
        """校验账号及改密撤销状态，再由 SimpleJWT 完成轮换和黑名单登记。"""
        try:
            refresh = RefreshToken(attrs["refresh_token"])
            user_id = refresh.payload.get(jwt_settings.USER_ID_CLAIM)
            if user_id is None:
                raise TokenError("Missing user claim")
            user = User.objects.get(**{jwt_settings.USER_ID_FIELD: user_id})
            if not jwt_settings.USER_AUTHENTICATION_RULE(user):
                raise TokenError("Inactive user")
            if jwt_settings.CHECK_REVOKE_TOKEN and refresh.payload.get(
                jwt_settings.REVOKE_TOKEN_CLAIM
            ) != get_md5_hash_password(user.password):
                raise TokenError("Password changed")

            tokens = JWTTokenRefreshSerializer().validate(
                {"refresh": attrs["refresh_token"]}
            )
        except (TokenError, AuthenticationFailed, User.DoesNotExist, ValueError, TypeError):
            raise BusinessException("Refresh Token 无效或已过期，请重新登录") from None

        return {
            "access_token": tokens["access"],
            "refresh_token": tokens.get("refresh", attrs["refresh_token"]),
        }


# 获取当前项目实际使用的用户模型。
User = get_user_model()


# 定义用户注册序列化器。
class RegisterSerializer(serializers.Serializer):
    """
    用户注册序列化器。

    主要职责：
    1. 根据注册方式校验邮箱、手机号是否必填；
    2. 校验用户名、邮箱、手机号是否重复；
    3. 校验两次密码及密码强度；
    4. 创建Django User和对应UserProfile；
    5. 保证整个注册过程具有事务一致性。
    """

    # 注册方式。
    # phone = 手机号注册；email = 邮箱注册。
    # 仅用于参数校验，不保存到数据库。
    register_type = serializers.ChoiceField(
        choices=(
            ("phone", "手机号注册"),
            ("email", "邮箱注册"),
        ),
        required=True,
        write_only=True,
        error_messages={
            "required": "请选择注册方式",
            "invalid_choice": "注册方式不正确，请选择phone或email",
            "null": "注册方式不能为空",
        },
    )

    # 用户名。
    # 两种注册方式都需要填写用户名。
    username = serializers.CharField(
        max_length=150,
        required=True,
        trim_whitespace=True,
        error_messages={
            "required": "请输入用户名",
            "blank": "用户名不能为空",
            "max_length": "用户名长度不能超过150个字符",
        },
    )

    # 邮箱。
    # 字段层面允许不传，是否必填由validate()根据注册方式判断。
    email = serializers.EmailField(
        required=False,
        allow_blank=True,
        allow_null=True,
        error_messages={
            "invalid": "邮箱格式不正确",
        },
    )

    # 手机号。
    # 字段层面允许不传，是否必填由validate()根据注册方式判断。
    phone = serializers.CharField(
        max_length=11,
        required=False,
        allow_blank=True,
        allow_null=True,
        trim_whitespace=True,
        error_messages={
            "max_length": "手机号格式不正确",
        },
    )

    # 昵称。
    # 非必填，未传或为空时生成随机昵称。
    nickname = serializers.CharField(
        max_length=50,
        required=False,
        allow_blank=True,
        trim_whitespace=True,
    )

    # 密码。
    # 不删除首尾空格，并在联合校验中执行密码强度规则。
    password = serializers.CharField(
        write_only=True,
        required=True,
        trim_whitespace=False,
        min_length=8,
        max_length=20,
        error_messages={
            "required": "请输入密码",
            "blank": "密码不能为空",
            "min_length": "密码长度不能少于8位",
            "max_length": "密码长度不能超过20个字符",
        },
    )

    # 确认密码。
    # 同样限制最大长度，两次密码是否一致由validate()判断。
    confirm_password = serializers.CharField(
        write_only=True,
        required=True,
        trim_whitespace=False,
        max_length=20,
        error_messages={
            "required": "请再次输入密码",
            "blank": "确认密码不能为空",
            "max_length": "确认密码长度不能超过20个字符",
        },
    )

    def validate_username(self, value):
        """
        校验用户名是否已存在。
        """

        if User.objects.filter(username=value).exists():
            raise serializers.ValidationError("用户名已存在")

        return value

    def validate_email(self, value):
        """
        校验已填写邮箱的唯一性，并统一转换为小写。
        """

        # 空邮箱不参与唯一性检查。
        # Django默认User使用空字符串表示未填写邮箱。
        if not value:
            return ""

        value = value.lower()

        # 使用iexact忽略邮箱大小写。
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("该邮箱已被注册")

        return value

    def validate_phone(self, value):
        """
        校验已填写手机号的格式及唯一性。
        """

        # 空手机号不参与格式及唯一性检查。
        # 使用None表示未填写，避免多个空字符串触发唯一约束。
        if not value:
            return None

        # 保留当前项目的手机号规则：
        # 11位数字，并且以1开头。
        if len(value) != 11 or not value.isdigit() or not value.startswith("1"):
            raise serializers.ValidationError("手机号格式不正确")

        if UserProfile.objects.filter(phone=value).exists():
            raise serializers.ValidationError("该手机号已被注册")

        return value

    def validate(self, attrs):
        """
        根据注册方式检查必填字段，并校验密码。
        """

        # ======================================
        # 按注册方式校验必填字段
        # ======================================

        register_type = attrs["register_type"]

        # 统一处理字段缺省、null和空字符串。
        email = attrs.get("email") or ""
        phone = attrs.get("phone") or None

        # 手机号注册必须填写手机号。
        if register_type == "phone" and not phone:
            raise serializers.ValidationError({"phone": "手机号注册时请输入手机号"})

        # 邮箱注册必须填写邮箱。
        if register_type == "email" and not email:
            raise serializers.ValidationError({"email": "邮箱注册时请输入邮箱"})

        # 将统一处理后的值交给后续创建逻辑。
        attrs["email"] = email
        attrs["phone"] = phone

        # ======================================
        # 校验两次密码是否一致
        # ======================================

        password = attrs.get("password")
        confirm_password = attrs.get("confirm_password")

        if password != confirm_password:
            raise serializers.ValidationError(
                {"confirm_password": "两次输入的密码不一致"}
            )
        # ======================================
        # 新增：密码字符组合校验
        # ======================================

        # 检查大写字母、小写字母、数字、英文特殊符号。
        character_types = (
            any("A" <= char <= "Z" for char in password),
            any("a" <= char <= "z" for char in password),
            any("0" <= char <= "9" for char in password),
            any(char in punctuation for char in password),
        )

        # 至少包含以上四类字符中的三类。
        if sum(character_types) < 3:
            raise serializers.ValidationError(
                {
                    "password": (
                        "密码必须包含大写字母、小写字母、数字、" "特殊符号中的至少三种"
                    )
                }
            )

        # ======================================
        # Django官方密码强度校验
        # ======================================

        # 使用尚未保存的用户信息进行密码相似度校验。
        # 与修改密码接口共用AUTH_PASSWORD_VALIDATORS。
        candidate_user = User(
            username=attrs["username"],
            email=email,
        )

        try:
            validate_password(
                password=password,
                user=candidate_user,
            )
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password": list(exc.messages)})

        return attrs

    # 创建用户。
    @transaction.atomic
    def create(self, validated_data):
        """
        创建User和UserProfile。

        transaction.atomic保证：
        任意一步失败都会整体回滚。
        """

        # 注册方式仅用于参数校验，不保存到数据库。
        validated_data.pop("register_type")

        # 确认密码仅用于一致性校验，不保存到数据库。
        validated_data.pop("confirm_password")

        # 取出原始密码，交给create_user执行安全哈希。
        password = validated_data.pop("password")

        # 邮箱注册可以不填写手机号。
        phone = validated_data.pop("phone", None) or None

        # 手机号注册可以不填写邮箱。
        email = validated_data.pop("email", "") or ""

        # 未传昵称或昵称为空时生成随机昵称。
        nickname = validated_data.pop("nickname", None)
        if not nickname:
            nickname = f"用户{uuid4().hex[:8]}"

        # 使用create_user创建用户，禁止直接保存明文密码。
        user = User.objects.create_user(
            username=validated_data["username"],
            email=email,
            password=password,
        )

        # 创建用户扩展资料。
        UserProfile.objects.create(
            user=user,
            phone=phone,
            nickname=nickname,
        )
        # 初始化新用户的支付宝、现金、微信账户。
        # 当前方法已处于注册事务中，初始化失败时整个注册过程回滚。
        AccountService.initialize_user_accounts(user)
        return user


# 定义当前用户信息序列化器。
class UserProfileSerializer(serializers.Serializer):
    """
    当前登录用户信息序列化器。

    主要用于：
    GET /api/v1/users/me/
    """

    # Django User 主键 ID。
    id = serializers.IntegerField(read_only=True)

    # 用户名。
    username = serializers.CharField(read_only=True)

    # 邮箱。
    email = serializers.EmailField(read_only=True)

    # 用户昵称。
    nickname = serializers.CharField(read_only=True)

    # 手机号。
    phone = serializers.CharField(read_only=True, allow_null=True)

    # 头像 URL。
    avatar = serializers.CharField(read_only=True, allow_null=True)

    # 性别。
    gender = serializers.IntegerField(read_only=True)

    # 性别中文名称。
    gender_display = serializers.CharField(read_only=True)

    # 生日。
    birthday = serializers.DateField(read_only=True, allow_null=True)

    # 默认货币。
    currency = serializers.CharField(read_only=True)

    # 默认时区。
    timezone = serializers.CharField(read_only=True)


# 定义当前用户资料修改序列化器。
class UpdateUserProfileSerializer(serializers.Serializer):
    """
    当前用户资料修改序列化器。

    主要职责：
    1. 校验邮箱格式；
    2. 校验手机号格式；
    3. 校验邮箱、手机号唯一性；
    4. 校验性别、生日等资料字段；
    5. 将校验后的数据交给 Service 层进行修改。
    """

    # 邮箱。
    email = serializers.EmailField(
        required=False,
        error_messages={
            "invalid": "邮箱格式不正确",
            "blank": "邮箱不能为空",
        },
    )

    # 用户昵称。
    nickname = serializers.CharField(
        max_length=50,
        required=False,
        allow_blank=True,
        trim_whitespace=True,
        error_messages={
            "max_length": "昵称长度不能超过50个字符",
        },
    )

    # 手机号。
    phone = serializers.CharField(
        max_length=11,
        required=False,
        allow_null=True,
        allow_blank=True,
        trim_whitespace=True,
    )

    # 性别。
    #
    # 与 UserProfile.Gender 对应：
    # 0 = 未知
    # 1 = 男
    # 2 = 女
    gender = serializers.ChoiceField(
        choices=UserProfile.Gender.choices,
        required=False,
    )

    # 生日。
    birthday = serializers.DateField(
        required=False,
        allow_null=True,
        error_messages={
            "invalid": "生日格式不正确，请使用 YYYY-MM-DD",
        },
    )

    # 默认货币。
    currency = serializers.CharField(
        max_length=10,
        required=False,
        trim_whitespace=True,
    )

    # 默认时区。
    timezone = serializers.CharField(
        max_length=50,
        required=False,
        trim_whitespace=True,
    )

    def __init__(self, *args, **kwargs):
        """
        初始化序列化器。

        这里保存当前登录用户，
        后续做邮箱、手机号唯一性校验时使用。
        """

        # 调用父类初始化方法。
        super().__init__(*args, **kwargs)

        # 从 serializer context 中获取当前 request。
        request = self.context.get("request")

        # 如果存在 request，
        # 保存当前登录用户。
        self.user = request.user if request else None

    def validate_nickname(self, value):
        """
        昵称为空时生成随机昵称；未传字段时保留原昵称。
        """
        if not value:
            return f"用户{uuid4().hex[:8]}"
        return value

    def validate_email(self, value):
        """
        校验邮箱是否已被其他用户使用。
        """

        # 将邮箱统一转换为小写。
        value = value.lower()

        # 查询是否存在其他用户使用相同邮箱。
        queryset = User.objects.filter(email__iexact=value)

        # 排除当前登录用户自己。
        if self.user:
            queryset = queryset.exclude(id=self.user.id)

        # 如果仍然存在记录，
        # 说明邮箱已经被其他用户使用。
        if queryset.exists():
            raise serializers.ValidationError("该邮箱已被其他用户使用")

        # 返回校验后的邮箱。
        return value

    def validate_phone(self, value):
        """
        校验手机号格式和唯一性。
        """

        # 允许用户清空手机号。
        if value in ("", None):
            return None

        # 手机号必须：
        # 1. 长度为11位；
        # 2. 全部为数字；
        # 3. 以1开头。
        if len(value) != 11 or not value.isdigit() or not value.startswith("1"):
            raise serializers.ValidationError("手机号格式不正确")

        # 查询是否已经存在相同手机号。
        queryset = UserProfile.objects.filter(phone=value)

        # 排除当前登录用户自己的 UserProfile。
        if self.user:
            queryset = queryset.exclude(user=self.user)

        # 如果存在其他用户使用该手机号，
        # 则不允许修改。
        if queryset.exists():
            raise serializers.ValidationError("该手机号已被其他用户使用")

        # 返回校验后的手机号。
        return value


# 定义当前用户修改密码序列化器
class ChangePasswordSerializer(serializers.Serializer):
    """
    修改密码序列化器。

    主要职责：
    1. 校验旧密码；
    2. 校验新密码和确认密码；
    3. 调用 Django 官方密码强度校验；
    4. 禁止新密码与旧密码相同。
    """

    # 当前正在使用的旧密码。
    old_password = serializers.CharField(
        required=True,
        write_only=True,
        trim_whitespace=False,
        error_messages={
            "required": "请输入旧密码",
            "blank": "旧密码不能为空",
        },
    )

    # 用户准备设置的新密码。
    new_password = serializers.CharField(
        required=True,
        write_only=True,
        trim_whitespace=False,
        error_messages={
            "required": "请输入新密码",
            "blank": "新密码不能为空",
        },
    )

    # 再次输入新密码。
    confirm_password = serializers.CharField(
        required=True,
        write_only=True,
        trim_whitespace=False,
        error_messages={
            "required": "请再次输入新密码",
            "blank": "确认密码不能为空",
        },
    )

    def __init__(self, *args, **kwargs):
        """
        初始化序列化器。

        从 context 中取得 request，
        方便获取当前登录用户。
        """

        # 调用父类初始化逻辑。
        super().__init__(*args, **kwargs)

        # 获取当前 HTTP 请求对象。
        request = self.context.get("request")

        # 获取当前登录用户。
        self.user = request.user if request else None

    def validate_old_password(self, value):
        """
        校验旧密码是否正确。
        """

        # 如果没有当前用户，
        # 直接判定校验失败。
        if self.user is None:
            raise serializers.ValidationError("无法获取当前登录用户")

        # 使用 Django check_password()
        # 校验旧密码。
        #
        # 不能直接：
        # value == self.user.password
        #
        # 因为数据库中的 password
        # 保存的是安全哈希值。
        if not self.user.check_password(value):
            raise serializers.ValidationError("旧密码错误")

        # 返回校验通过的旧密码。
        return value

    def validate(self, attrs):
        """
        对新密码进行联合校验。
        """

        # 获取旧密码。
        old_password = attrs["old_password"]

        # 获取新密码。
        new_password = attrs["new_password"]

        # 获取确认密码。
        confirm_password = attrs["confirm_password"]

        # ==============================
        # 两次新密码必须一致
        # ==============================

        if new_password != confirm_password:
            raise serializers.ValidationError(
                {"confirm_password": ("两次输入的新密码不一致")}
            )

        # ==============================
        # 新密码不能等于旧密码
        # ==============================

        if old_password == new_password:
            raise serializers.ValidationError(
                {"new_password": ("新密码不能与旧密码相同")}
            )

        # ==============================
        # Django 官方密码强度校验
        # ==============================

        try:
            # 调用 Django 官方校验器。
            #
            # 会读取 settings.py 中：
            # AUTH_PASSWORD_VALIDATORS
            #
            # 对密码长度、常见密码、
            # 与用户信息相似程度等进行校验。
            validate_password(
                password=new_password,
                user=self.user,
            )

        # Django 的 validate_password
        # 抛出的不是 DRF ValidationError，
        # 因此需要转换。
        except DjangoValidationError as exc:

            # 将 Django 的错误信息
            # 转换为 DRF 可以正常处理的格式。
            raise serializers.ValidationError({"new_password": list(exc.messages)})

        # 所有校验通过后返回数据。
        return attrs


# 定义退出登录序列化器。
class LogoutSerializer(serializers.Serializer):
    """
    用户退出登录序列化器。

    主要职责：
    1. 接收 Refresh Token；
    2. 校验参数是否为空。

    Token 真正的黑名单处理交给 Service 层完成。
    """

    # 接收前端传来的 Refresh Token。
    refresh_token = serializers.CharField(
        # 必填。
        required=True,
        # Token 不允许为空字符串。
        allow_blank=False,
        # Token 只用于写入校验，
        # 不需要在响应中返回。
        write_only=True,
        # 不自动去除 Token 内容中的字符。
        trim_whitespace=True,
        # 自定义参数错误提示。
        error_messages={
            "required": "请提供 Refresh Token",
            "blank": "Refresh Token 不能为空",
        },
    )


class AvatarUploadSerializer(serializers.Serializer):
    """
    用户头像上传序列化器。

    负责：
    1. 校验是否上传图片；
    2. 校验图片大小；
    3. 校验图片格式。
    """

    # 接收上传的头像文件。
    avatar = serializers.ImageField(
        required=True,
        allow_null=False,
        error_messages={
            "required": "请选择头像文件",
            "null": "头像文件不能为空",
            "invalid_image": "上传的文件不是有效图片",
        },
    )

    def validate_avatar(self, value):
        """
        校验头像文件。
        """

        # ==============================
        # 文件大小限制
        # ==============================

        # 最大允许 5MB。
        max_size = 5 * 1024 * 1024

        # 如果文件超过限制，拒绝上传。
        if value.size > max_size:
            raise serializers.ValidationError("头像大小不能超过5MB")

        # ==============================
        # 图片格式限制
        # ==============================

        # 获取图片 MIME 类型。
        content_type = value.content_type

        # 系统允许的头像格式。
        allowed_types = {
            "image/jpeg",
            "image/png",
            "image/webp",
            "image/gif",
        }

        # 如果不是允许的图片格式，
        # 则拒绝上传。
        if content_type not in allowed_types:
            raise serializers.ValidationError("头像仅支持 JPG、PNG、WEBP、GIF 格式")

        # 校验通过。
        return value


class PasswordResetSendCodeSerializer(PasswordResetContactSerializer):
    """
    发送找回密码验证码。
    """


class PasswordResetVerifyCodeSerializer(PasswordResetContactSerializer):
    """
    校验找回密码验证码。
    """

    code = serializers.CharField(
        min_length=6,
        max_length=6,
    )


class PasswordResetSerializer(serializers.Serializer):
    """
    重置密码。
    """

    reset_token = serializers.CharField()

    new_password = serializers.CharField(
        write_only=True,
    )

    confirm_password = serializers.CharField(
        write_only=True,
    )

    def validate(
        self,
        attrs,
    ):
        """
        校验两次密码。
        """

        new_password = attrs["new_password"]

        confirm_password = attrs["confirm_password"]

        if new_password != confirm_password:
            raise serializers.ValidationError("两次输入的密码不一致")

        # 使用Django密码安全规则，失败时转为DRF参数错误，供前端展示。
        try:
            validate_password(new_password)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"new_password": list(exc.messages)})

        return attrs
