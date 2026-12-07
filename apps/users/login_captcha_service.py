"""登录图形验证码：PNG图片、短期缓存、一次性校验，默认不返回明文答案。"""
import base64
import secrets
from io import BytesIO
from uuid import uuid4

from django.conf import settings
from django.core.cache import cache
from django.utils.crypto import salted_hmac
from PIL import Image, ImageDraw, ImageFont

from common.exceptions import BusinessException


class LoginCaptchaService:
    TIMEOUT = 120
    LENGTH = 4
    # 排除容易混淆的0/O、1/I/L，统一大写生成、大小写无关校验。
    ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"

    @classmethod
    def generate_code(cls):
        return "".join(secrets.choice(cls.ALPHABET) for _ in range(cls.LENGTH))

    @staticmethod
    def _digest(captcha_id, code):
        # 缓存不存明文答案；摘要绑定随机ID并使用Django密钥，避免直接枚举短码哈希。
        return salted_hmac("login-captcha", f"{captcha_id}:{code.upper()}", algorithm="sha256").hexdigest()

    @staticmethod
    def render_image(code):
        """绘制PNG而非包含明文字母的SVG，加入轻度旋转、噪点和干扰线。"""
        image = Image.new("RGB", (156, 52), "#f0faf8")
        draw = ImageDraw.Draw(image)
        for _ in range(65):
            x, y = secrets.randbelow(156), secrets.randbelow(52)
            draw.point((x, y), fill=(120, 175, 165))
        font = ImageFont.load_default(size=32)
        for index, char in enumerate(code):
            glyph = Image.new("RGBA", (38, 48), (0, 0, 0, 0))
            ImageDraw.Draw(glyph).text((5, 3), char, font=font, fill=(20, 85 + secrets.randbelow(45), 95, 255))
            glyph = glyph.rotate(secrets.randbelow(19) - 9, resample=Image.Resampling.BICUBIC)
            image.paste(glyph, (index * 36 + 4, 1), glyph)
        for _ in range(3):
            draw.line((0, secrets.randbelow(52), 155, secrets.randbelow(52)), fill=(95, 160, 150), width=1)
        output = BytesIO()
        image.save(output, format="PNG")
        return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")

    @classmethod
    def create(cls):
        captcha_id = str(uuid4())
        code = cls.generate_code()
        image = cls.render_image(code)
        cache.set(f"login_captcha:{captcha_id}", cls._digest(captcha_id, code), timeout=cls.TIMEOUT)
        data = {"captcha_id": captcha_id, "image": image, "expires_in": cls.TIMEOUT}
        # 仅在显式启用测试开关时返回当前图片的答案，方便 Apifox 自动提取。
        # 缓存仍只保存摘要，有效期、一次性校验和请求频率限制继续生效。
        if getattr(settings, "LOGIN_CAPTCHA_RETURN_CODE", False):
            data["captcha_code"] = code
        return data

    @classmethod
    def verify(cls, captcha_id, code):
        # cache.add在共享Redis中原子抢占，不能用get后delete冒充一次性并发校验。
        # 只有一个请求能使用此ID，错误答案同样消耗验证码，限制同图枚举。
        captcha_id = str(captcha_id)
        claimed = cache.add(f"login_captcha_used:{captcha_id}", True, timeout=cls.TIMEOUT)
        key = f"login_captcha:{captcha_id}"
        digest = cache.get(key) if claimed else None
        if claimed:
            cache.delete(key)
        if digest is None or not secrets.compare_digest(digest, cls._digest(captcha_id, code.strip())):
            raise BusinessException("图形验证码错误或已过期，请刷新后重试")
