"""真实登录接口与图片验证码的有效期、一次性、节流及认证顺序验证。"""
import base64
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from PIL import Image
from rest_framework.test import APITestCase

from common.exceptions import BusinessException
from .login_captcha_service import LoginCaptchaService


class LoginCaptchaTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="captcha-user", email="captcha@example.com", password="Test@123456")

    def captcha(self):
        with patch.object(LoginCaptchaService, "generate_code", return_value="A2B3"):
            response = self.client.get("/api/v1/auth/captcha/")
        self.assertEqual(response.status_code, 200)
        return response.data["data"]

    def login(self, captcha, code="A2B3", password="Test@123456"):
        return self.client.post("/api/v1/auth/login/", {
            "username": self.user.username, "password": password,
            "captcha_id": captcha["captcha_id"], "captcha_code": code,
        }, format="json")

    def test_image_is_png_no_answer_and_cache_contains_only_keyed_digest(self):
        captcha = self.captcha()
        self.assertEqual(set(captcha), {"captcha_id", "image", "expires_in"})
        self.assertEqual(captcha["expires_in"], 120)
        self.assertTrue(captcha["image"].startswith("data:image/png;base64,"))
        image = Image.open(BytesIO(base64.b64decode(captcha["image"].split(",", 1)[1])))
        self.assertEqual(image.format, "PNG")
        self.assertEqual(image.size, (156, 52))
        digest = cache.get("login_captcha:" + captcha["captcha_id"])
        self.assertEqual(len(digest), 64)
        self.assertNotEqual(digest, "A2B3")

    @override_settings(LOGIN_CAPTCHA_RETURN_CODE=True)
    def test_debug_switch_returns_current_answer_without_changing_one_time_verification(self):
        captcha = self.captcha()
        self.assertEqual(set(captcha), {"captcha_id", "image", "expires_in", "captcha_code"})
        self.assertEqual(captcha["captcha_code"], "A2B3")
        digest = cache.get("login_captcha:" + captcha["captcha_id"])
        self.assertEqual(len(digest), 64)
        self.assertNotEqual(digest, captcha["captcha_code"])
        self.assertEqual(self.login(captcha, captcha["captcha_code"]).status_code, 200)
        self.assertEqual(self.login(captcha, captcha["captcha_code"]).status_code, 400)

    @override_settings(DEBUG=True, LOGIN_CAPTCHA_RETURN_CODE=False)
    def test_debug_mode_alone_does_not_expose_the_answer(self):
        self.assertNotIn("captcha_code", self.captcha())

    def test_valid_lowercase_code_allows_password_login_and_replay_is_rejected(self):
        captcha = self.captcha()
        first = self.login(captcha, " a2b3 ")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.data["data"]["user"]["id"], self.user.id)
        self.assertTrue(first.data["data"]["access_token"])
        self.assertEqual(self.login(captcha).status_code, 400)

    def test_wrong_answer_consumes_image_before_password_authentication(self):
        captcha = self.captcha()
        with patch("apps.users.serializers.authenticate") as authenticate:
            self.assertEqual(self.login(captcha, "ZZZZ").status_code, 400)
            authenticate.assert_not_called()
        self.assertEqual(self.login(captcha).status_code, 400)

    def test_wrong_password_consumes_valid_image_and_requires_refresh(self):
        captcha = self.captcha()
        self.assertEqual(self.login(captcha, password="wrong-password").status_code, 400)
        self.assertEqual(self.login(captcha).status_code, 400)
        self.assertEqual(self.login(self.captcha()).status_code, 200)

    def test_expired_code_is_rejected(self):
        captcha = self.captcha()
        with patch("time.time", return_value=time.time() + 121):
            self.assertEqual(self.login(captcha).status_code, 400)

    def test_missing_or_malformed_captcha_fields_never_issue_tokens(self):
        for fields in ({}, {"captcha_id": "invalid", "captcha_code": "A2B3"},
                       {"captcha_id": self.captcha()["captcha_id"], "captcha_code": ""},
                       {"captcha_id": self.captcha()["captcha_id"], "captcha_code": "12345"}):
            response = self.client.post("/api/v1/auth/login/", {"username": self.user.username, "password": "Test@123456", **fields}, format="json")
            self.assertEqual(response.status_code, 400)
            self.assertIsNone(response.data["data"])

    def test_expired_authorization_header_does_not_block_public_captcha_or_login(self):
        self.client.credentials(HTTP_AUTHORIZATION="Bearer invalid-old-token")
        captcha = self.captcha()
        self.assertEqual(self.login(captcha).status_code, 200)

    def test_fresh_captcha_id_is_independent_of_old_image(self):
        a, b = self.captcha(), self.captcha()
        self.assertNotEqual(a["captcha_id"], b["captcha_id"])
        self.assertEqual(self.login(a).status_code, 200)
        self.assertEqual(self.login(b).status_code, 200)

    def test_same_id_can_only_be_claimed_once_under_concurrent_verification(self):
        captcha = self.captcha()

        def verify(_):
            try:
                LoginCaptchaService.verify(captcha["captcha_id"], "A2B3")
                return True
            except BusinessException:
                return False

        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertEqual(sorted(executor.map(verify, range(2))), [False, True])

    def test_image_endpoint_disables_browser_cache_and_rate_limits_requests(self):
        response = self.client.get("/api/v1/auth/captcha/")
        self.assertIn("no-store", response["Cache-Control"])
        for _ in range(29):
            self.assertEqual(self.client.get("/api/v1/auth/captcha/").status_code, 200)
        self.assertEqual(self.client.get("/api/v1/auth/captcha/").status_code, 429)

    def test_login_endpoint_has_independent_rate_limit(self):
        for _ in range(60):
            self.assertEqual(self.client.post("/api/v1/auth/login/", {}, format="json").status_code, 400)
        self.assertEqual(self.client.post("/api/v1/auth/login/", {}, format="json").status_code, 429)

    def test_code_generation_uses_only_legible_characters(self):
        for _ in range(30):
            code = LoginCaptchaService.generate_code()
            self.assertEqual(len(code), 4)
            self.assertTrue(all(char in LoginCaptchaService.ALPHABET for char in code))
