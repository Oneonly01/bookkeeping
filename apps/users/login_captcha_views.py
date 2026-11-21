"""匿名获取登录验证码，不使用已有JWT认证、不将响应交给浏览器缓存。"""
from rest_framework.permissions import AllowAny
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from common.response import ApiResponse
from .login_captcha_service import LoginCaptchaService


class LoginCaptchaThrottle(AnonRateThrottle):
    scope = "login_captcha"
    rate = "30/min"


class LoginAttemptThrottle(AnonRateThrottle):
    scope = "login_attempt"
    rate = "60/min"


class LoginCaptchaView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [LoginCaptchaThrottle]

    def get(self, request):
        response = ApiResponse.success(message="获取图形验证码成功", data=LoginCaptchaService.create())
        response["Cache-Control"] = "no-store, private"
        response["Pragma"] = "no-cache"
        return response
