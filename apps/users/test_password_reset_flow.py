"""验证登录页找回流程使用的三个匿名接口及弱密码错误响应。"""
from django.contrib.auth import get_user_model
from django.core.cache import cache
from rest_framework.test import APITestCase


class PasswordResetFlowTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="reset-owner", email="reset@example.com", password="OldTest@123456")

    def post(self, path, data):
        return self.client.post("/api/v1/password-reset/" + path, data, format="json")

    def token(self):
        response = self.post("send-code/", {"account": self.user.email})
        self.assertEqual(response.status_code, 200)
        code = response.data["data"]["debug_code"]
        response = self.post("verify-code/", {"account": self.user.email, "code": code})
        self.assertEqual(response.status_code, 200)
        return response.data["data"]["reset_token"]

    def test_full_flow_resets_password_and_consumes_token(self):
        token = self.token()
        data = {"reset_token": token, "new_password": "NewTest@987654", "confirm_password": "NewTest@987654"}
        self.assertEqual(self.post("", data).status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("NewTest@987654"))
        self.assertFalse(self.user.check_password("OldTest@123456"))
        self.assertEqual(self.post("", data).status_code, 400)

    def test_weak_or_mismatched_password_returns_400_without_consuming_token(self):
        token = self.token()
        for password, confirmation in (("12345678", "12345678"), ("NewTest@987654", "different")):
            response = self.post("", {"reset_token": token, "new_password": password, "confirm_password": confirmation})
            self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("OldTest@123456"))
        self.assertEqual(self.post("", {"reset_token": token, "new_password": "NewTest@987654", "confirm_password": "NewTest@987654"}).status_code, 200)

    def test_wrong_code_unknown_user_and_expired_token_are_rejected(self):
        self.assertEqual(self.post("send-code/", {"account": "not-existing"}).status_code, 400)
        self.assertEqual(self.post("verify-code/", {"account": self.user.username, "code": "000000"}).status_code, 400)
        token = self.token()
        cache.delete("password_reset_token:" + token)
        self.assertEqual(self.post("", {"reset_token": token, "new_password": "NewTest@987654", "confirm_password": "NewTest@987654"}).status_code, 400)
