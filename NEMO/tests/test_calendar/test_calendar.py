import json
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from NEMO.models import (
    Account,
    Area,
    AreaAccessRecord,
    Project,
    Reservation,
    Tool,
    UsageEvent,
    User,
)
from NEMO.tests.test_utilities import NEMOTestCaseMixin, create_user_and_project


class CalendarTestCase(NEMOTestCaseMixin, TestCase):
    tool = None
    owner = None

    def setUp(self):
        global tool, owner
        owner = User.objects.create(username="mctest", first_name="Testy", last_name="McTester")
        tool = Tool.objects.create(name="test_tool", primary_owner=owner, _category="Imaging")

    def test_calendar_urls(self):
        # if not logged in, it should send an error message
        response = self.client.get(reverse("calendar"), follow=True)
        self.assert_response_is_failed_login(response)

        self.login_as_user()
        response = self.client.get(reverse("calendar"), follow=True)
        self.assertEqual(response.status_code, 200)

        response = self.client.get(reverse("calendar", kwargs={"item_type": "tool", "item_id": tool.id}), follow=True)
        self.assertEqual(response.status_code, 200)


class CalendarDynamicQuestionTestCase(NEMOTestCaseMixin, TestCase):
    def setUp(self):
        self.user, self.project = create_user_and_project()
        self.tool = Tool.objects.create(name="Calendar question tool", primary_owner=self.user)
        self.start = (timezone.localtime() + timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
        self.end = self.start + timedelta(hours=1)
        self.login_as(self.user)

    def feed(self, event_type, **params):
        response = self.client.get(
            reverse("event_feed"),
            {
                "start": (self.start - timedelta(days=1)).date().isoformat(),
                "end": (self.end + timedelta(days=1)).date().isoformat(),
                "event_type": event_type,
                **params,
            },
        )
        self.assertEqual(response.status_code, 200)
        return json.loads(response.content)

    def create_reservation(self, questions, answers):
        return Reservation.objects.create(
            user=self.user,
            creator=self.user,
            tool=self.tool,
            project=self.project,
            start=self.start,
            end=self.end,
            short_notice=False,
            question_data=json.dumps(self.saved_answers(questions, answers)),
        )

    def create_usage_event(self, pre_questions, post_questions, pre_answers, post_answers, in_progress=False):
        return UsageEvent.objects.create(
            user=self.user,
            operator=self.user,
            project=self.project,
            tool=self.tool,
            start=timezone.now() - timedelta(minutes=30) if in_progress else self.start,
            end=None if in_progress else self.end,
            pre_run_data=json.dumps(self.saved_answers(pre_questions, pre_answers)),
            run_data=json.dumps(self.saved_answers(post_questions, post_answers)),
        )

    @staticmethod
    def saved_answers(questions, answers):
        return {question["name"]: {**question, **answers.get(question["name"], {})} for question in questions}

    def test_calendar_answers_for_saved_data_returns_strings(self):
        from NEMO.templatetags.custom_tags_and_filters import dynamic_form_get_calendar_answers_for_saved_data

        saved_data = {
            "note": {"type": "textbox", "title": "Note", "calendar": True, "user_input": "hello"},
            "options": {
                "type": "checkbox",
                "title": "Options",
                "calendar": True,
                "suffix": "choice",
                "user_input": ["one", "", "two"],
            },
            "empty": {"type": "textbox", "title": "Empty", "calendar": True, "user_input": ""},
            "zero": {"type": "number", "title": "Zero", "calendar": True, "suffix": "kg", "user_input": 0},
            "false": {"type": "checkbox", "title": "False", "calendar": True, "user_input": False},
            "mapping": {
                "type": "textbox",
                "title": "Mapping",
                "calendar": True,
                "suffix": "item",
                "user_input": {"first": 0, "second": False, "empty": ""},
            },
            "items": {
                "type": "group",
                "title": "Items",
                "calendar": True,
                "user_input": {"0": {"value": "excluded"}},
            },
        }

        self.assertEqual(
            dynamic_form_get_calendar_answers_for_saved_data(saved_data),
            {
                "note": "Note: hello",
                "options": "Options: one choice, two choice",
                "empty": "",
                "zero": "Zero: 0 kg",
                "false": "False: False",
                "mapping": "Mapping: 0 item, False item",
            },
        )

    def test_reservation_feed_shows_only_opted_in_answers(self):
        special_answer = 'Glass "A" <script>\nsecond line'
        self.create_reservation(
            [
                {"name": "material", "type": "textbox", "title": "Material", "calendar": True},
                {"name": "private", "type": "textbox", "title": "Private", "calendar": False},
                {"name": "options", "type": "checkbox", "title": "Options", "calendar": True},
                {"name": "quantity", "type": "number", "title": "Quantity", "suffix": "kg", "calendar": True},
                {"name": "enabled", "type": "checkbox", "title": "Enabled", "calendar": True},
                {
                    "name": "samples",
                    "type": "group",
                    "title": "Samples",
                    "calendar": True,
                    "max_number": 3,
                    "questions": [
                        {"name": "kind", "type": "textbox", "title": "Kind", "calendar": True},
                        {"name": "secret", "type": "textbox", "title": "Secret"},
                    ],
                },
            ],
            {
                "material": {"type": "textbox", "user_input": special_answer},
                "private": {"type": "textbox", "user_input": "hidden reservation answer"},
                "options": {"type": "checkbox", "user_input": ["One", "Two"]},
                "quantity": {"type": "number", "user_input": 0},
                "enabled": {"type": "checkbox", "user_input": False},
                "samples": {
                    "type": "group",
                    "user_input": {
                        "0": {"kind": "First", "secret": "hidden group answer"},
                        "1": {"kind": "Second", "secret": "hidden group answer"},
                    },
                },
            },
        )

        event = self.feed("reservations", item_type="tool", item_id=self.tool.id)[0]

        self.assertIn(special_answer, event["title"])
        self.assertIn("Options: One, Two", event["title"])
        self.assertIn("Quantity: 0 kg", event["title"])
        self.assertIn("Enabled: False", event["title"])
        self.assertNotIn("Samples", event["title"])
        self.assertNotIn("First", event["title"])
        self.assertNotIn("Second", event["title"])
        self.assertNotIn("hidden reservation answer", event["title"])
        self.assertNotIn("hidden group answer", event["title"])

    def test_usage_feed_combines_pre_and_post_answers_with_post_precedence(self):
        usage_event = self.create_usage_event(
            [
                {"name": "same", "type": "textbox", "title": "Pre answer", "calendar": True},
                {"name": "pre_only", "type": "textbox", "title": "Before usage", "calendar": True},
                {"name": "shared_title_pre", "type": "textbox", "title": "Shared title", "calendar": True},
                {"name": "post_unflagged", "type": "textbox", "title": "Pre opted", "calendar": True},
                {"name": "group_collision", "type": "textbox", "title": "Pre group collision", "calendar": True},
                {
                    "name": "pre_group",
                    "type": "group",
                    "title": "Pre group",
                    "calendar": True,
                    "questions": [{"name": "value", "title": "Pre group value", "calendar": True}],
                },
                {"name": "hidden", "type": "textbox", "title": "Private pre", "calendar": False},
            ],
            [
                {"name": "same", "type": "textbox", "title": "Post answer", "calendar": True},
                {"name": "post_only", "type": "textbox", "title": "After usage", "calendar": True},
                {"name": "shared_title_post", "type": "textbox", "title": "Shared title", "calendar": True},
                {
                    "name": "post_unflagged",
                    "type": "textbox",
                    "title": "Private post for pre question",
                    "calendar": False,
                },
                {
                    "name": "group_collision",
                    "type": "group",
                    "title": "Post group collision",
                    "calendar": True,
                    "questions": [{"name": "value", "title": "Post group value", "calendar": True}],
                },
                {"name": "hidden", "type": "textbox", "title": "Private post", "calendar": False},
            ],
            {
                "same": {"type": "textbox", "user_input": "old pre value"},
                "pre_only": {"type": "textbox", "user_input": "before"},
                "shared_title_pre": {"type": "textbox", "user_input": "pre same-title value"},
                "post_unflagged": {"type": "textbox", "user_input": "keep this pre value"},
                "group_collision": {"type": "textbox", "user_input": "keep pre scalar answer"},
                "pre_group": {"type": "group", "user_input": {"0": {"value": "hidden pre group answer"}}},
                "hidden": {"type": "textbox", "user_input": "hidden pre value"},
            },
            {
                "same": {"type": "textbox", "user_input": "new post value"},
                "post_only": {"type": "textbox", "user_input": "after"},
                "shared_title_post": {"type": "textbox", "user_input": "post same-title value"},
                "post_unflagged": {"type": "textbox", "user_input": "hidden post value for same name"},
                "group_collision": {"type": "group", "user_input": {"0": {"value": "hidden post group answer"}}},
                "hidden": {"type": "textbox", "user_input": "hidden post value"},
            },
        )

        events = self.feed("reservations and use", all_areastools="true")
        event = next(event for event in events if event["id"] == usage_event.id)

        self.assertIn("Post answer: new post value", event["title"])
        self.assertNotIn("old pre value", event["title"])
        self.assertIn("Before usage: before", event["title"])
        self.assertIn("After usage: after", event["title"])
        self.assertIn("Shared title: pre same-title value", event["title"])
        self.assertIn("Shared title: post same-title value", event["title"])
        self.assertIn("Pre opted: keep this pre value", event["title"])
        self.assertIn("Pre group collision: keep pre scalar answer", event["title"])
        self.assertNotIn("Pre group 1 -", event["title"])
        self.assertNotIn("Post group collision 1 -", event["title"])
        self.assertNotIn("Pre group value", event["title"])
        self.assertNotIn("Post group value", event["title"])
        self.assertNotIn("hidden pre group answer", event["title"])
        self.assertNotIn("hidden post group answer", event["title"])
        self.assertNotIn("hidden post value for same name", event["title"])
        self.assertNotIn("hidden pre value", event["title"])
        self.assertNotIn("hidden post value", event["title"])

    def test_empty_post_answer_overrides_pre_answer(self):
        usage_event = self.create_usage_event(
            [{"name": "same", "type": "textbox", "title": "Pre answer", "calendar": True}],
            [{"name": "same", "type": "textbox", "title": "Post answer", "calendar": True}],
            {"same": {"user_input": "old pre value"}},
            {},
        )

        events = self.feed("reservations and use", all_areastools="true")
        event = next(event for event in events if event["id"] == usage_event.id)

        self.assertNotIn("old pre value", event["title"])
        self.assertNotIn("Pre answer", event["title"])
        self.assertNotIn("Post answer", event["title"])

    def test_combined_feed_handles_area_access_project_colors(self):
        self.project.project_calendar_color = "#123456"
        self.project.save(update_fields=["project_calendar_color"])
        usage_event = self.create_usage_event([], [], {}, {})
        reservation = self.create_reservation([], {})

        colored_area = Area.objects.create(name="Colored area")
        AreaAccessRecord.objects.create(
            area=colored_area, customer=self.user, project=self.project, start=self.start, end=self.end
        )

        default_color_project = Project.objects.create(
            name="Default color project", account=Account.objects.create(name="Default color account")
        )
        default_color_area = Area.objects.create(name="Default color area", area_calendar_color="#654321")
        AreaAccessRecord.objects.create(
            area=default_color_area,
            customer=self.user,
            project=default_color_project,
            start=self.start,
            end=self.end,
        )

        events = self.feed("reservations and use", all_areastools="true")

        self.assertTrue(any(event["details_url"].endswith(f"/usage/{usage_event.id}/") for event in events))
        self.assertTrue(any(event["details_url"].endswith(f"/reservation/{reservation.id}/") for event in events))
        colored_area_event = next(event for event in events if "Colored area access" in event["title"])
        default_color_area_event = next(event for event in events if "Default color area access" in event["title"])
        self.assertEqual(colored_area_event["color"], "#123456")
        self.assertEqual(default_color_area_event["color"], default_color_area.get_calendar_usage_color())

    def test_specific_user_feed_shows_reservation_and_usage_answers(self):
        reservation = self.create_reservation(
            [{"name": "reservation_note", "type": "textbox", "title": "Reservation note", "calendar": True}],
            {"reservation_note": {"type": "textbox", "user_input": "reservation answer"}},
        )
        usage_event = self.create_usage_event(
            [{"name": "usage_note", "type": "textbox", "title": "Usage note", "calendar": True}],
            [],
            {"usage_note": {"type": "textbox", "user_input": "usage answer"}},
            {},
            in_progress=True,
        )
        staff = User.objects.create(username="calendar_staff", is_staff=True)
        self.login_as(staff)

        events = self.feed("specific user", user=self.user.id)
        reservation_event = next(event for event in events if event["title"].startswith("Reservation for the"))
        usage_event_output = next(event for event in events if event["title"].startswith("Usage of the"))

        self.assertEqual(reservation_event["id"], reservation.id)
        self.assertEqual(usage_event_output["id"], usage_event.id)
        self.assertIn("Reservation note: reservation answer", reservation_event["title"])
        self.assertIn("Usage note: usage answer", usage_event_output["title"])
