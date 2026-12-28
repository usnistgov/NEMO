import os
import tempfile
from unittest.mock import patch

from django.core.signals import request_finished
from django.test import TestCase, override_settings

from NEMO.tests.test_utilities import NEMOTestCaseMixin
from NEMO.urls import urlpatterns


class MediaSecurityTests(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.settings_override = override_settings(MEDIA_ROOT=self.directory.name)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        for path, content in (
            ("protected/secret.txt", b"secret"),
            ("public.txt", b"public"),
            ("protectedness.txt", b"other"),
        ):
            full_path = os.path.join(self.directory.name, path)
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, "wb") as file:
                file.write(content)
        for pattern in urlpatterns:
            if getattr(pattern, "name", None) in ("media", "media_protected"):
                root = (
                    self.directory.name if pattern.name == "media" else os.path.join(self.directory.name, "protected")
                )
                patcher = patch.dict(pattern.default_args, {"document_root": root})
                patcher.start()
                self.addCleanup(patcher.stop)

    def test_non_staff_cannot_access_normalized_protected_paths(self):
        self.login_as_user()
        for url in (
            "/media//protected/secret.txt",
            "/media/./protected/secret.txt",
            "/media/%2e/protected/secret.txt",
            "/media/x/../protected/secret.txt",
            "/api/media/protected/secret.txt",
            "/api/media/./protected/secret.txt",
            "/api/media/x/../protected/secret.txt",
            "/api/media/.%252Fprotected%252Fsecret.txt",
            "/api/media/.%255Cprotected%255Csecret.txt",
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.get("/media/protected/secret.txt").status_code, 302)

    def test_public_and_staff_access(self):
        self.login_as_user()
        for url, content in (
            ("/media/public.txt", b"public"),
            ("/api/media/public.txt", b"public"),
            ("/api/media/protectedness.txt", b"other"),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(b"".join(response.streaming_content), content)
        self.login_as_staff()
        for url in (
            "/media/protected/secret.txt",
            "/media/./protected/secret.txt",
            "/api/media/protected/secret.txt",
            "/api/media/./protected/secret.txt",
            "/api/media/.%252Fprotected%252Fsecret.txt",
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(b"".join(response.streaming_content), b"secret")

    def test_responses_finish_once_and_authenticated_requests_continue(self):
        self.login_as_user()
        finished_requests = []

        def record_request_finished(sender, **kwargs):
            finished_requests.append(None)

        request_finished.connect(record_request_finished, weak=False)
        self.addCleanup(request_finished.disconnect, record_request_finished)

        response = self.client.get("/api/media/protected/secret.txt")
        self.assertEqual(response.status_code, 403)
        self.assertTrue(response.closed)
        self.assertEqual(len(finished_requests), 1)

        finished_requests.clear()
        response = self.client.get("/media/public.txt")
        self.assertTrue(response.streaming)
        self.assertEqual(b"".join(response.streaming_content), b"public")
        self.assertTrue(response.closed)
        self.assertEqual(len(finished_requests), 1)

        finished_requests.clear()
        response = self.client.get("/api/media/public.txt")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), b"public")
        self.assertEqual(len(finished_requests), 1)

    def test_anonymous_and_missing_files(self):
        self.assertNotEqual(self.client.get("/media/public.txt").status_code, 200)
        self.assertNotEqual(self.client.get("/api/media/public.txt").status_code, 200)
        self.login_as_user()
        self.assertEqual(self.client.get("/api/media/").status_code, 404)
        self.assertEqual(self.client.get("/api/media/missing.txt").status_code, 404)
