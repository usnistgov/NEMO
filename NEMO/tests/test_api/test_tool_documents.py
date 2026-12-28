from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from NEMO.models import Tool, ToolDocuments
from NEMO.tests.test_utilities import NEMOTestCaseMixin


class ToolDocumentsAPITestCase(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        self.user = self.login_as_user()
        self.tool = Tool.objects.create(name="Test tool")
        self.tool_url = reverse("tool-detail", args=[self.tool.id])
        self.documents_url = reverse("tool_documents-list")

    def add_permissions(self, *permissions):
        self.user.user_permissions.add(
            *Permission.objects.filter(codename__in=[f"{permission}_tooldocuments" for permission in permissions])
        )

    def test_tool_includes_document_ids_and_supports_expansion(self):
        self.user.user_permissions.add(Permission.objects.get(codename="view_tool"))
        response = self.client.get(self.tool_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["tool_documents"], [])

        self.user.user_permissions.add(Permission.objects.get(codename="add_tooldocuments"))
        document = self.client.post(
            self.documents_url,
            {"tool": self.tool.id, "url": "https://example.com/manual.pdf", "name": "Manual"},
        ).data
        self.user.user_permissions.add(Permission.objects.get(codename="view_tooldocuments"))

        response = self.client.get(self.tool_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["tool_documents"], [document["id"]])

        response = self.client.get(f"{self.tool_url}?expand=tool_documents")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["tool_documents"][0]["url"], "https://example.com/manual.pdf")

    def test_tool_documents_endpoint_filters_and_enforces_permissions(self):
        other_tool = Tool.objects.create(name="Other tool")
        document = ToolDocuments.objects.create(tool=self.tool, url="https://example.com/manual.pdf")
        ToolDocuments.objects.create(tool=other_tool, url="https://example.com/other.pdf")

        response = self.client.get(self.documents_url)
        self.assertEqual(response.status_code, 403)

        self.add_permissions("view")
        response = self.client.get(self.documents_url, {"tool": self.tool.id})
        self.assertEqual(response.status_code, 200)
        results = response.data if isinstance(response.data, list) else response.data["results"]
        self.assertEqual([item["id"] for item in results], [document.id])

        response = self.client.get(reverse("tool_documents-detail", args=[document.id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["tool"], self.tool.id)

    def test_tool_documents_endpoint_validates_and_supports_crud(self):
        data = {"tool": self.tool.id, "name": "Manual"}
        response = self.client.post(self.documents_url, data)
        self.assertEqual(response.status_code, 403)

        self.add_permissions("add", "view")
        response = self.client.post(self.documents_url, data)
        self.assertEqual(response.status_code, 400)

        data["document"] = SimpleUploadedFile("manual.pdf", b"manual content", content_type="application/pdf")
        data["url"] = "https://example.com/manual.pdf"
        response = self.client.post(self.documents_url, data)
        self.assertEqual(response.status_code, 400)

        del data["document"]
        data["url"] = "https://example.com/manual.pdf"
        response = self.client.post(self.documents_url, data)
        self.assertEqual(response.status_code, 200)
        document_id = response.data["id"]

        response = self.client.patch(
            reverse("tool_documents-detail", args=[document_id]),
            {"name": "Updated manual"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)

        self.add_permissions("change", "delete")
        response = self.client.patch(
            reverse("tool_documents-detail", args=[document_id]),
            {"name": "Updated manual"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["name"], "Updated manual")

        response = self.client.delete(reverse("tool_documents-detail", args=[document_id]))
        self.assertEqual(response.status_code, 204)
        self.assertFalse(ToolDocuments.objects.filter(id=document_id).exists())
