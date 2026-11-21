"""找回仅手机号/邮箱，至少一项且双项必须属于同一账号。"""
from django.contrib.auth import get_user_model
from django.core.cache import cache
from rest_framework.test import APITestCase
from .models import UserProfile


class PasswordResetContactTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="contact-owner", email="contact@example.com", password="OldTest@123456")
        UserProfile.objects.create(user=self.user, phone="13800000009")
        self.other = get_user_model().objects.create_user(username="other-contact", email="other@example.com")
        UserProfile.objects.create(user=self.other, phone="13800000008")

    def post(self, path, data):
        return self.client.post("/api/v1/password-reset/" + path, data, format="json")

    def test_phone_only_email_only_and_matching_both_can_finish_flow(self):
        for contact in ({"phone": "13800000009"}, {"email": "CONTACT@EXAMPLE.COM"},
                        {"phone": "13800000009", "email": "contact@example.com"},
                        {"phone": "", "email": "contact@example.com"},
                        {"phone": "13800000009", "email": ""}):
            with self.subTest(contact=contact):
                response = self.post("send-code/", contact)
                self.assertEqual(response.status_code, 200, response.data)
                code = response.data["data"]["debug_code"]
                verified = self.post("verify-code/", {**contact, "code": code})
                self.assertEqual(verified.status_code, 200, verified.data)
                reset = self.post("", {"reset_token": verified.data["data"]["reset_token"], "new_password": "NewTest@987654", "confirm_password": "NewTest@987654"})
                self.assertEqual(reset.status_code, 200)

    def test_missing_blank_invalid_contacts_or_username_cannot_get_or_verify_code(self):
        cases = ({}, {"phone": "", "email": ""}, {"phone": "123"}, {"email": "not-email"},
                 {"account": self.user.username}, {"username": self.user.username},
                 {"phone": "13800000009", "email": "bad"},
                 {"phone": "13800000009", "account": "13800000009"})
        for contact in cases:
            for path in ("send-code/", "verify-code/"):
                with self.subTest(contact=contact, path=path):
                    data = {**contact, "code": "123456"} if path == "verify-code/" else contact
                    self.assertEqual(self.post(path, data).status_code, 400)

    def test_both_contacts_for_different_users_are_rejected(self):
        contact = {"phone": "13800000009", "email": self.other.email}
        self.assertEqual(self.post("send-code/", contact).status_code, 400)
        sent = self.post("send-code/", {"phone": "13800000009"})
        self.assertEqual(self.post("verify-code/", {**contact, "code": sent.data["data"]["debug_code"]}).status_code, 400)

    def test_email_formatted_username_does_not_override_registered_email_owner(self):
        shadow = get_user_model().objects.create_user(username=self.user.email, email="shadow@example.com")
        sent = self.post("send-code/", {"email": self.user.email})
        self.assertEqual(sent.status_code, 200)
        self.assertEqual(sent.data["data"]["login_account"], self.user.username)
        self.assertNotEqual(sent.data["data"]["login_account"], shadow.username)
