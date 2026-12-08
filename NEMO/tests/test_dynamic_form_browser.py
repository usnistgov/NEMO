import base64
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest import skipUnless

from django.http import QueryDict
from django.test import TestCase

from NEMO.exceptions import RequiredUnansweredQuestionsException
from NEMO.models import Tool
from NEMO.tests.test_utilities import NEMOTestCaseMixin
from NEMO.utilities import EmptyHttpRequest
from NEMO.widgets.dynamic_form import DynamicForm

CHROME_BINARY = shutil.which("google-chrome") or next(
    (
        path
        for path in (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        )
        if Path(path).is_file()
    ),
    None,
)


@skipUnless(CHROME_BINARY, "Google Chrome or Chromium is required for browser FormData comparisons")
class TestDynamicFormBrowser(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        self.tool = Tool.objects.create()

    def browser_form_data(self, rendered_form):
        browser_script = """
            const form = document.getElementById("post-usage-form");
            const payload = {
                entries: Array.from(new FormData(form).entries()),
                valid: form.checkValidity()
            };
            document.body.innerHTML = "<pre id='browser-result'>" +
                btoa(unescape(encodeURIComponent(JSON.stringify(payload)))) + "</pre>";
        """
        document = f"""<!doctype html>
            <html><body>
                <form id="post-usage-form">{rendered_form}</form>
                <script>{browser_script}</script>
            </body></html>
        """
        project_root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory(dir=project_root) as temporary_directory:
            temporary_path = Path(temporary_directory)
            html_path = temporary_path / "dynamic-form.html"
            html_path.write_text(document)
            browser_result = subprocess.run(
                [
                    CHROME_BINARY,
                    "--headless",
                    "--no-sandbox",
                    "--disable-gpu",
                    "--disable-dev-shm-usage",
                    "--no-first-run",
                    "--no-default-browser-check",
                    f"--user-data-dir={temporary_path / 'chrome-profile'}",
                    "--virtual-time-budget=1000",
                    "--dump-dom",
                    html_path.as_uri(),
                ],
                capture_output=True,
                text=True,
                timeout=20,
            )

        self.assertEqual(
            browser_result.returncode,
            0,
            f"Chrome failed to serialize the form:\n{browser_result.stderr}",
        )
        match = re.search(r"<pre id=\"browser-result\">([^<]+)</pre>", browser_result.stdout)
        self.assertIsNotNone(match, f"Chrome did not return the form data:\n{browser_result.stdout}")
        return json.loads(base64.b64decode(match.group(1)))

    def make_request(self, entries):
        request = EmptyHttpRequest()
        request.POST = QueryDict(mutable=True)
        for name, value in entries:
            request.POST.appendlist(name, value)
        return request

    def render_prefilled_form(self, questions, pre_usage_data):
        dynamic_form = DynamicForm(json.dumps(questions), initial_data=pre_usage_data)
        return dynamic_form.render(self.tool, "post_usage_questions")

    def test_seeded_extraction_matches_browser_serialized_prefilled_form(self):
        questions = [
            {"name": "text", "type": "textbox", "title": "Text"},
            {"name": "quantity", "type": "number", "title": "Quantity", "choices": ["a", "b", "c"]},
            {"name": "notes", "type": "textarea", "title": "Notes", "auto_resize": False},
            {"name": "radio", "type": "radio", "title": "Radio", "choices": ["first", "second"]},
            {"name": "stale_radio", "type": "radio", "title": "Stale radio", "choices": ["first", "second"]},
            {"name": "dropdown", "type": "dropdown", "title": "Dropdown", "choices": ["first", "second"]},
            {"name": "stale_dropdown", "type": "dropdown", "title": "Stale dropdown", "choices": ["first", "second"]},
            {"name": "selected", "type": "checkbox", "title": "Selected", "choices": ["first", "second"]},
            {"name": "stale_checkbox", "type": "checkbox", "title": "Stale checkbox", "choices": ["first", "second"]},
            {"name": "defaulted", "type": "textbox", "title": "Defaulted", "default_value": "default"},
            {"name": "total", "type": "formula", "title": "Total", "formula": "quantity*2"},
        ]
        pre_usage_data = json.dumps(
            {
                "text": {"type": "textbox", "user_input": "Sample"},
                "quantity": {"type": "number", "user_input": "2"},
                "notes": {"type": "textarea", "user_input": "Line one\nLine two"},
                "radio": {"type": "radio", "user_input": "second"},
                "stale_radio": {"type": "radio", "user_input": "old choice"},
                "dropdown": {"type": "dropdown", "user_input": "first"},
                "stale_dropdown": {"type": "dropdown", "user_input": "old choice"},
                "selected": {"type": "checkbox", "user_input": ["first", "second"]},
                "stale_checkbox": {"type": "checkbox", "user_input": ["old choice"]},
                "total": {"type": "formula", "user_input": "999"},
            }
        )

        browser_result = self.browser_form_data(self.render_prefilled_form(questions, pre_usage_data))
        browser_request = self.make_request(browser_result["entries"])
        browser_extraction = DynamicForm(json.dumps(questions)).extract(browser_request)
        seeded_extraction = DynamicForm(json.dumps(questions)).extract_with_initial_data(pre_usage_data)

        self.assertTrue(browser_result["valid"])
        self.assertEqual(
            seeded_extraction,
            browser_extraction,
            f"Browser FormData entries: {browser_result['entries']}",
        )
        extracted_data = json.loads(browser_extraction)
        self.assertEqual(extracted_data["notes"]["user_input"], "Line one\nLine two")
        self.assertEqual(extracted_data["total"]["user_input"], "4")
        for question_name in ("stale_radio", "stale_dropdown", "stale_checkbox"):
            self.assertNotIn("user_input", extracted_data[question_name])

    def test_seeded_group_extraction_matches_browser_formdata(self):
        questions = [
            {
                "name": "items",
                "type": "group",
                "title": "Items",
                "max_number": 3,
                "questions": [
                    {"name": "quantity", "type": "number", "title": "Quantity", "choices": ["a", "b", "c"]},
                    {"name": "comment", "type": "textbox", "title": "Comment"},
                    {"name": "total", "type": "formula", "title": "Total", "formula": "quantity*2"},
                ],
            }
        ]
        pre_usage_data = json.dumps(
            {
                "items": {
                    "type": "group",
                    "user_input": {
                        "0": {"quantity": "2", "comment": "First item", "total": "999"},
                        "1": {"quantity": "3", "comment": "Second item", "total": "999"},
                    },
                }
            }
        )

        browser_result = self.browser_form_data(self.render_prefilled_form(questions, pre_usage_data))
        browser_request = self.make_request(browser_result["entries"])
        browser_extraction = DynamicForm(json.dumps(questions)).extract(browser_request)
        seeded_extraction = DynamicForm(json.dumps(questions)).extract_with_initial_data(pre_usage_data)

        self.assertTrue(browser_result["valid"])
        self.assertEqual(
            seeded_extraction,
            browser_extraction,
            f"Browser FormData entries: {browser_result['entries']}",
        )
        extracted_rows = json.loads(browser_extraction)["items"]["user_input"]
        self.assertEqual(extracted_rows["0"]["total"], "4")
        self.assertEqual(extracted_rows["1"]["total"], "6")

    def test_required_unanswered_formdata_matches_seeded_extraction_error(self):
        questions = [{"name": "comment", "type": "textbox", "title": "Comment", "required": True}]
        pre_usage_data = json.dumps({"comment": {"type": "textbox", "user_input": ""}})

        browser_result = self.browser_form_data(self.render_prefilled_form(questions, pre_usage_data))
        browser_request = self.make_request(browser_result["entries"])

        with self.assertRaises(RequiredUnansweredQuestionsException) as browser_error:
            DynamicForm(json.dumps(questions)).extract(browser_request)
        with self.assertRaises(RequiredUnansweredQuestionsException) as seeded_error:
            DynamicForm(json.dumps(questions)).extract_with_initial_data(pre_usage_data)

        self.assertFalse(browser_result["valid"], f"Browser result: {browser_result}")
        self.assertEqual(seeded_error.exception.run_data, browser_error.exception.run_data)
        self.assertEqual(
            [question.name for question in seeded_error.exception.questions],
            [question.name for question in browser_error.exception.questions],
        )
