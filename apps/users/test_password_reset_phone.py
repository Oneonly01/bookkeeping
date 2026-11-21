"""手机号找回与用户名/邮箱兼容性验证，不发送短信，不创建或改绑用户。"""
from django.contrib.auth import get_user_model
from django.core.cache import cache
from rest_framework.test import APITestCase

from .models import UserProfile
from .password_reset_service import PasswordResetService


class PasswordResetPhoneTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="phone-reset-owner", email="phone@example.com", password="OldTest@123456")
        self.profile = UserProfile.objects.create(user=self.user, phone="13800000009")

    def post(self, path, body):
        return self.client.post("/api/v1/password-reset/" + path, body, format="json")

    def test_phone_full_flow_returns_real_username_and_resets_same_user(self):
        response = self.post("send-code/", {"account": " 13800000009 "})
        self.assertEqual(response.status_code, 200)
        data = response.data["data"]
        self.assertEqual(data["account"], "13800000009")
        self.assertEqual(data["login_account"], self.user.username)
        verified = self.post("verify-code/", {"account": "13800000009", "code": data["debug_code"]})
        self.assertEqual(verified.status_code, 200)
        response = self.post("", {"reset_token": verified.data["data"]["reset_token"], "new_password": "NewTest@987654", "confirm_password": "NewTest@987654"})
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("NewTest@987654"))
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.phone, "13800000009")
        self.assertEqual(get_user_model().objects.count(), 1)

    def test_unknown_unbound_and_disabled_phone_cannot_get_code(self):
        self.assertEqual(self.post("send-code/", {"account": "13800000008"}).status_code, 400)
        self.profile.phone = None
        self.profile.save()
        self.assertEqual(self.post("send-code/", {"account": "13800000009"}).status_code, 400)
        self.profile.phone = "13800000009"
        self.profile.save()
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.post("send-code/", {"account": "13800000009"}).status_code, 400)

    def test_email_and_case_insensitive_email_still_work(self):
        for account in (self.user.email, "PHONE@EXAMPLE.COM"):
            self.assertEqual(self.post("send-code/", {"account": account}).status_code, 200)

    def test_numeric_username_does_not_override_bound_phone(self):
        other = get_user_model().objects.create_user(username="13800000009", password="Test@123456")
        self.assertEqual(PasswordResetService.find_user("13800000009").pk, self.user.pk)

    def test_duplicate_legacy_email_rejected_but_phone_is_unambiguous(self):
        get_user_model().objects.create_user(username="legacy", email="PHONE@example.com")
        self.assertEqual(self.post("send-code/", {"account": self.user.email}).status_code, 400)
        self.assertEqual(self.post("send-code/", {"account": self.profile.phone}).status_code, 200)

    def test_code_for_phone_owner_cannot_reset_another_phone_owner(self):
        other = get_user_model().objects.create_user(username="phone-other")
        UserProfile.objects.create(user=other, phone="13800000008")
        response = self.post("send-code/", {"account": self.profile.phone})
        self.assertEqual(self.post("verify-code/", {"account": "13800000008", "code": response.data["data"]["debug_code"]}).status_code, 400)
