import json
from types import SimpleNamespace

from django.http import QueryDict
from django.template import Context, Template
from django.test import TestCase
from django.utils.html import escape

from NEMO.exceptions import RequiredUnansweredQuestionsException
from NEMO.models import Tool
from NEMO.tests.test_utilities import NEMOTestCaseMixin
from NEMO.utilities import EmptyHttpRequest
from NEMO.widgets.dynamic_form import DynamicForm, PostUsageGroupQuestion, prepare_questions_and_answers_for_saved_data


class TestDynamicForm(NEMOTestCaseMixin, TestCase):

    def setUp(self):
        self.tool = Tool.objects.create()

    def test_dynamic_form_answer_formatter_handles_suffixes_and_falsey_values(self):
        from NEMO.templatetags.custom_tags_and_filters import dynamic_form_format_answer_value

        self.assertEqual(dynamic_form_format_answer_value(None), "")
        self.assertEqual(dynamic_form_format_answer_value({"user_input": None}), "")
        self.assertEqual(dynamic_form_format_answer_value({"user_input": ""}), "")
        self.assertEqual(dynamic_form_format_answer_value({"user_input": 0}), "0")
        self.assertEqual(dynamic_form_format_answer_value({"user_input": False}), "False")
        self.assertEqual(
            dynamic_form_format_answer_value({"user_input": [0, False, None, "", "2"], "suffix": "kg"}),
            "0 kg, False kg, 2 kg",
        )
        self.assertEqual(
            dynamic_form_format_answer_value({"user_input": {"first": 0, "second": False, "empty": ""}}),
            "0, False",
        )
        self.assertEqual(dynamic_form_format_answer_value({"user_input": "answer", "suffix": ""}), "answer")
        self.assertEqual(
            dynamic_form_format_answer_value(
                {"name": "weight", "question": {"title": "Weight", "suffix": "kg"}, "answer": 0, "has_answer": True}
            ),
            "0 kg",
        )
        self.assertEqual(
            dynamic_form_format_answer_value(
                {"name": "empty", "question": {"title": "Empty", "suffix": "kg"}, "answer": None, "has_answer": False}
            ),
            "",
        )

    def test_calendar_enabled_group_question_is_rejected(self):
        questions = [
            {
                "name": "items",
                "type": "group",
                "title": "Items",
                "max_number": 2,
                "calendar": True,
                "questions": [{"name": "item", "type": "textbox", "title": "Item"}],
            }
        ]

        with self.assertRaisesRegex(Exception, "Calendar cannot be enabled on group question 'items'"):
            DynamicForm(json.dumps(questions)).validate(self.tool, "pre_usage_question")

    def test_calendar_enabled_group_subquestion_is_rejected(self):
        questions = [
            {
                "name": "items",
                "type": "group",
                "title": "Items",
                "max_number": 2,
                "questions": [
                    {"name": "item", "type": "textbox", "title": "Item", "calendar": True},
                ],
            }
        ]

        with self.assertRaisesRegex(Exception, "Calendar cannot be enabled on sub-question 'item' in group 'items'"):
            DynamicForm(json.dumps(questions)).validate(self.tool, "pre_usage_question")

    def test_calendar_enabled_regular_question_is_allowed(self):
        questions = [
            {"name": "note", "type": "textbox", "title": "Note", "calendar": True},
            {
                "name": "items",
                "type": "group",
                "title": "Items",
                "max_number": 2,
                "calendar": False,
                "questions": [
                    {"name": "item", "type": "textbox", "title": "Item", "calendar": False},
                    {"name": "comment", "type": "textbox", "title": "Comment"},
                ],
            },
        ]

        DynamicForm(json.dumps(questions)).validate(self.tool, "pre_usage_question")

    def test_prepare_question_answers_prepares_saved_group_rows_with_child_answers(self):
        saved_data = {
            "note": {"type": "textbox", "title": "Note", "user_input": "hello"},
            "items": {
                "type": "group",
                "title": "Items",
                "questions": [
                    {"name": "quantity", "title": "Quantity", "suffix": "kg"},
                    {"name": "comment", "title": "Comment"},
                ],
                "user_input": {"0": {"quantity": "2", "unknown": "legacy"}, "1": {"comment": "second"}},
            },
            "empty": {"type": "group", "questions": [{"name": "value", "title": "Value"}]},
        }

        answers = prepare_questions_and_answers_for_saved_data(saved_data)

        self.assertEqual(
            answers[0],
            {
                "name": "note",
                "question": {"type": "textbox", "title": "Note", "name": "note"},
                "answer": "hello",
                "has_answer": True,
            },
        )
        self.assertEqual(answers[1]["name"], "items")
        self.assertEqual(answers[1]["question"]["questions"], saved_data["items"]["questions"])
        self.assertEqual(
            answers[1]["answer"],
            [
                {
                    "index": "0",
                    "answers": {
                        "quantity": {
                            **saved_data["items"]["questions"][0],
                            "user_input": "2",
                        },
                        "unknown": {"name": "unknown", "user_input": "legacy"},
                    },
                },
                {
                    "index": "1",
                    "answers": {"comment": {**saved_data["items"]["questions"][1], "user_input": "second"}},
                },
            ],
        )
        self.assertEqual(answers[2]["name"], "empty")
        self.assertEqual(answers[2]["answer"], [])
        self.assertFalse(answers[2]["has_answer"])
        self.assertEqual(prepare_questions_and_answers_for_saved_data(None), [])

    def test_prepare_question_answers_distinguishes_missing_null_and_falsey_answers(self):
        answers = prepare_questions_and_answers_for_saved_data(
            {
                "missing": {"type": "textbox", "title": "Missing"},
                "null": {"type": "textbox", "title": "Null", "user_input": None},
                "empty": {"type": "textbox", "title": "Empty", "user_input": ""},
                "zero": {"type": "number", "title": "Zero", "user_input": 0},
                "false": {"type": "checkbox", "title": "False", "user_input": False},
                "list": {"type": "checkbox", "title": "List", "user_input": []},
            }
        )

        self.assertEqual([answer["answer"] for answer in answers], [None, None, "", 0, False, []])
        self.assertEqual([answer["has_answer"] for answer in answers], [False, True, True, True, True, True])

    def test_group_answers_include_renders_prepared_rows(self):
        group_data = {
            "type": "group",
            "user_input": {
                "0": {
                    "amount": "2",
                    "comment": "<script>\nsecond line",
                    "count": 0,
                    "enabled": False,
                    "private": "private answer",
                    "legacy": "old",
                    "untitled": "fallback answer",
                },
                "1": {"amount": ["3", "", "4"], "private": "another private answer", "later": "hidden"},
            },
            "questions": [
                {
                    "name": "amount",
                    "title": "A very long amount question title that should be shortened with an ellipsis",
                    "suffix": "kg",
                },
                {"name": "comment", "title": "<script>Comment</script>"},
                {"name": "count", "title": "Count", "suffix": "items"},
                {"name": "enabled", "title": "Enabled"},
                {"name": "private", "readonly": True},
                {"name": "untitled", "title": ""},
            ],
        }
        rows = prepare_questions_and_answers_for_saved_data({"items": group_data})[0]["answer"]
        template = Template('{% include "dynamic_form/dynamic_form_group_answers.html" with rows=rows %}')
        rendered = template.render(Context({"rows": rows}))

        long_title = "A very long amount question title that should be shortened with an ellipsis"
        self.assertInHTML(f'<summary title="{long_title}"><span>{long_title}</span></summary>', rendered)
        escaped_title = "&lt;script&gt;Comment&lt;/script&gt;"
        self.assertInHTML(f'<summary title="{escaped_title}"><span>{escaped_title}</span></summary>', rendered)
        self.assertNotIn('<summary title="<script>', rendered)
        self.assertInHTML('<summary title="legacy"><span>legacy</span></summary>', rendered)
        self.assertInHTML('<summary title="untitled"><span>untitled</span></summary>', rendered)
        self.assertIn("2 kg", rendered)
        self.assertIn("3 kg, 4 kg", rendered)
        self.assertIn("0 items", rendered)
        self.assertIn("False", rendered)
        self.assertIn("&lt;script&gt;<br>second line", rendered)
        self.assertIn("<td></td>", rendered)
        self.assertNotIn("private", rendered)
        self.assertNotIn("private answer", rendered)
        self.assertNotIn("later", rendered)
        self.assertNotIn("hidden", rendered)

        empty_rows = prepare_questions_and_answers_for_saved_data({"empty": {"type": "group"}})[0]["answer"]
        self.assertEqual(template.render(Context({"rows": empty_rows})).strip(), "")

    def test_usage_answers_include_renders_plain_answers_and_nested_group_table(self):
        saved_data = {
            "note": {"type": "textarea", "title": "Note", "user_input": "<script>unsafe</script>\nsecond line"},
            "choices": {"type": "checkbox", "title": "Choices", "suffix": "kg", "user_input": ["One", "", "Two"]},
            "zero": {"type": "number", "title": "Zero", "suffix": "items", "user_input": 0},
            "flag": {"type": "checkbox", "title": "Flag", "user_input": False},
            "unanswered": {"type": "textbox", "title": "Unanswered", "suffix": "kg"},
            "null_answer": {"type": "textbox", "title": "Null answer", "suffix": "kg", "user_input": None},
            "items": {
                "type": "group",
                "title": "Items",
                "questions": [
                    {"name": "quantity", "title": "Quantity", "suffix": "kg"},
                    {"name": "hidden_quantity", "title": "Readonly quantity", "readonly": True},
                ],
                "user_input": {"0": {"quantity": "2", "hidden_quantity": "readonly child"}},
            },
            "hidden": {"type": "textbox", "title": "Hidden", "readonly": True, "user_input": "secret"},
        }
        template = Template('{% include "dynamic_form/dynamic_form_answers.html" with saved_data=saved_data %}')
        rendered = template.render(Context({"saved_data": saved_data}))

        self.assertIn('class="dynamic-form-answers"', rendered)
        self.assertIn('class="table usage-question-answers"', rendered)
        self.assertIn('class="dynamic-form-answer-question"', rendered)
        self.assertIn('class="dynamic-form-answer-value dynamic-form-answer-group"', rendered)
        self.assertNotIn('class="table table-striped"', rendered)
        self.assertIn('class="table table-bordered table-condensed"', rendered)
        self.assertNotIn("table-striped", rendered)
        self.assertIn('class="table-responsive dynamic-form-answer-group-wrapper"', rendered)
        self.assertIn('class="dynamic-form-answer-group-heading"', rendered)
        self.assertIn('<tr class="active">', rendered)
        self.assertIn("Note", rendered)
        self.assertIn("&lt;script&gt;unsafe&lt;/script&gt;<br>second line", rendered)
        self.assertIn("One kg, Two kg", rendered)
        self.assertIn("0 items", rendered)
        self.assertIn("False", rendered)
        self.assertNotIn("None", rendered)
        self.assertIn("Items", rendered)
        self.assertIn("2 kg", rendered)
        self.assertNotIn("hidden_quantity", rendered)
        self.assertNotIn("readonly child", rendered)
        self.assertNotIn("Hidden", rendered)
        self.assertNotIn("secret", rendered)

    def test_mobile_individual_reservation_uses_shared_answers_table(self):
        user = SimpleNamespace(id=1, username="alice")
        reservation_user = SimpleNamespace(username="alice")
        reservation = SimpleNamespace(
            id=1,
            title="Reservation",
            reservation_item="Tool",
            user_id=1,
            user=reservation_user,
            start="start",
            end="end",
            question_data_json={
                "note": {"type": "textbox", "title": "Note", "user_input": "<script>unsafe</script>"},
                "items": {
                    "type": "group",
                    "title": "Items",
                    "questions": [
                        {"name": "quantity", "title": "Quantity"},
                        {"name": "hidden_quantity", "title": "Readonly quantity", "readonly": True},
                    ],
                    "user_input": {"0": {"quantity": "2", "hidden_quantity": "group secret", "legacy": "legacy value"}},
                },
                "readonly": {"type": "textbox", "title": "Readonly", "readonly": True, "user_input": "visible"},
            },
            project=None,
            creator=reservation_user,
            creation_time="created",
            self_configuration=False,
            short_notice=False,
            configurationoption_set=SimpleNamespace(exists=lambda: False, all=lambda: []),
            additional_information="",
            missed=False,
            cancelled=False,
            has_not_ended=False,
        )
        template = Template('{% include "mobile/individual_reservation.html" %}')
        rendered = template.render(
            Context({"reservation": reservation, "user": user, "personal_schedule": False, "customizations": {}})
        )

        self.assertIn('class="table usage-question-answers"', rendered)
        self.assertIn("Note", rendered)
        self.assertIn("&lt;script&gt;unsafe&lt;/script&gt;", rendered)
        self.assertIn("Items", rendered)
        self.assertInHTML('<summary title="Quantity"><span>Quantity</span></summary>', rendered)
        self.assertIn("2", rendered)
        self.assertNotIn("Readonly", rendered)
        self.assertNotIn("visible", rendered)
        self.assertNotIn("Readonly quantity", rendered)
        self.assertNotIn("group secret", rendered)
        self.assertIn("legacy", rendered)
        self.assertIn("legacy value", rendered)

        reservation.question_data_json = {}
        rendered_without_answers = template.render(
            Context({"reservation": reservation, "user": user, "personal_schedule": False, "customizations": {}})
        )
        self.assertNotIn("usage-question-answers", rendered_without_answers)

    def test_kiosk_individual_reservation_uses_shared_answers_table(self):
        customer = SimpleNamespace(id=1)
        owner = SimpleNamespace(id=2)
        reservation = SimpleNamespace(
            id=1,
            title="Reservation",
            tool=SimpleNamespace(id=1),
            start=1,
            end=2,
            question_data_json={
                "note": {"type": "textbox", "title": "Note", "user_input": "visible answer"},
                "readonly": {"type": "textbox", "title": "Readonly", "readonly": True, "user_input": "hidden answer"},
                "items": {
                    "type": "group",
                    "title": "Items",
                    "questions": [
                        {"name": "quantity", "title": "Quantity"},
                        {"name": "hidden_quantity", "title": "Readonly quantity", "readonly": True},
                    ],
                    "user_input": {"0": {"quantity": "2", "hidden_quantity": "hidden child"}},
                },
            },
            project=None,
            creator=owner,
            user=owner,
            creation_time="created",
            self_configuration=False,
            short_notice=False,
            configurationoption_set=SimpleNamespace(exists=lambda: False, all=lambda: []),
            additional_information="",
            missed=False,
            cancelled=False,
            has_not_ended=False,
        )
        template = Template('{% include "kiosk/individual_reservation.html" %}')
        rendered = template.render(Context({"reservation": reservation, "customer": customer, "now": 3}))

        self.assertIn('class="table usage-question-answers"', rendered)
        self.assertIn("Note", rendered)
        self.assertIn("visible answer", rendered)
        self.assertIn("Items", rendered)
        self.assertInHTML('<summary title="Quantity"><span>Quantity</span></summary>', rendered)
        self.assertIn("2", rendered)
        self.assertNotIn("Readonly", rendered)
        self.assertNotIn("hidden answer", rendered)
        self.assertNotIn("hidden child", rendered)

    def test_extract_with_initial_data_matches_prefilled_post_form(self):
        questions = [
            {
                "name": "quantity",
                "type": "number",
                "title": "Quantity",
                "default_value": "1",
                "choices": ["a", "b", "c"],
            },
            {"name": "text_with_choices", "type": "textbox", "title": "Text", "choices": ["a", "b", "c"]},
            {"name": "defaulted", "type": "number", "title": "Defaulted", "default_value": "5"},
            {
                "name": "choice",
                "type": "dropdown",
                "title": "Choice",
                "choices": ["new", "other"],
                "default_value": "new",
            },
            {"name": "selected", "type": "checkbox", "title": "Selected", "choices": ["first", "second"]},
            {
                "name": "unselected",
                "type": "checkbox",
                "title": "Unselected",
                "choices": ["first", "second"],
                "default_value": "stale",
            },
        ]
        pre_run_data = json.dumps(
            {
                "quantity": {"type": "number", "user_input": "2"},
                "text_with_choices": {"type": "textbox", "user_input": "custom text"},
                "choice": {"type": "dropdown", "user_input": "old choice"},
                "selected": {"type": "checkbox", "user_input": ["first"]},
                "pre_only": {"type": "text", "user_input": "ignored"},
            }
        )

        request = EmptyHttpRequest()
        request.POST = QueryDict(mutable=True)
        request.POST.update(
            {
                "df_quantity": "2",
                "df_text_with_choices": "custom text",
                "df_defaulted": "5",
                "df_choice": "",
            }
        )
        request.POST.setlist("df_selected", ["first"])

        extracted = DynamicForm(json.dumps(questions)).extract_with_initial_data(pre_run_data)
        expected = DynamicForm(json.dumps(questions)).extract(request)

        self.assertEqual(extracted, expected)
        extracted_json = json.loads(extracted)
        self.assertEqual(extracted_json["quantity"]["user_input"], "2")
        self.assertEqual(extracted_json["text_with_choices"]["user_input"], "custom text")
        self.assertEqual(extracted_json["defaulted"]["user_input"], "5")
        self.assertEqual(extracted_json["selected"]["user_input"], ["first"])
        self.assertNotIn("user_input", extracted_json["choice"])
        self.assertNotIn("user_input", extracted_json["unselected"])
        self.assertNotIn("pre_only", extracted_json)

    def test_extract_with_initial_data_matches_prefilled_group_formulas(self):
        questions = [
            {
                "name": "items",
                "type": "group",
                "title": "Items",
                "max_number": 3,
                "questions": [
                    {
                        "name": "quantity",
                        "type": "number",
                        "title": "Quantity",
                        "choices": ["a", "b", "c"],
                    },
                    {"name": "comment", "type": "textbox", "title": "Comment", "required": True},
                    {
                        "name": "total",
                        "type": "formula",
                        "title": "Total",
                        "formula": "quantity*2",
                    },
                ],
            }
        ]
        pre_run_data = json.dumps(
            {
                "items": {
                    "type": "group",
                    "user_input": {
                        "0": {"quantity": "2", "comment": "First item"},
                        "1": {"quantity": "3", "comment": "Second item"},
                    },
                }
            }
        )

        request = EmptyHttpRequest()
        request.POST = QueryDict(mutable=True)
        request.POST.update(
            {
                "df_quantity": "2",
                "df_comment": "First item",
                "df_total": "",
                "df_quantity_1": "3",
                "df_comment_1": "Second item",
                "df_total_1": "",
            }
        )

        extracted = DynamicForm(json.dumps(questions)).extract_with_initial_data(pre_run_data)
        expected = DynamicForm(json.dumps(questions)).extract(request)

        self.assertEqual(extracted, expected)
        rows = json.loads(extracted)["items"]["user_input"]
        self.assertEqual(rows["0"], {"quantity": "2", "comment": "First item", "total": "4"})
        self.assertEqual(rows["1"], {"quantity": "3", "comment": "Second item", "total": "6"})

    def test_extract_with_initial_data_matches_required_group_questions(self):
        questions = [
            {
                "name": "items",
                "type": "group",
                "title": "Items",
                "max_number": 2,
                "questions": [
                    {"name": "quantity", "type": "number", "title": "Quantity"},
                    {"name": "comment", "type": "textbox", "title": "Comment", "required": True},
                ],
            }
        ]
        pre_run_data = json.dumps({"items": {"type": "group", "user_input": {"0": {"quantity": "2", "comment": ""}}}})
        request = EmptyHttpRequest()
        request.POST = QueryDict(mutable=True)
        request.POST.update({"df_quantity": "2", "df_comment": ""})

        with self.assertRaises(RequiredUnansweredQuestionsException) as actual_error:
            DynamicForm(json.dumps(questions)).extract_with_initial_data(pre_run_data)
        with self.assertRaises(RequiredUnansweredQuestionsException) as expected_error:
            DynamicForm(json.dumps(questions)).extract(request)

        self.assertEqual(actual_error.exception.run_data, expected_error.exception.run_data)
        self.assertEqual(
            [question.name for question in actual_error.exception.questions],
            [question.name for question in expected_error.exception.questions],
        )

    def test_question_with_initial_data(self):
        # question and initial data
        initial_data = {"test": {"type": "number", "user_input": "2"}}
        data = [
            {"name": "test", "type": "number", "title": "Pair of wafer trays", "max-width": 250},
        ]
        data_with_default = [
            {"name": "test", "type": "number", "title": "Pair of wafer trays", "max-width": 250, "default_value": "1"},
        ]

        # question with initial and no default => initial
        dynamic_form = DynamicForm(json.dumps(data), initial_data=initial_data)
        dynamic_form.validate(self.tool, "pre_usage_question")
        question = [question for question in dynamic_form.questions if question.name == "test"][0]
        self.assertEqual(question.get_default_value(), initial_data["test"]["user_input"])

        # question with no initial data at all => None
        dynamic_form = DynamicForm(json.dumps(data), initial_data=None)
        question = [question for question in dynamic_form.questions if question.name == "test"][0]
        self.assertEqual(question.get_default_value(), None)

        # question with no initial data but default in question => default
        dynamic_form = DynamicForm(json.dumps(data_with_default))
        question = [question for question in dynamic_form.questions if question.name == "test"][0]
        self.assertEqual(question.get_default_value(), data_with_default[0]["default_value"])

        # question with initial data and default in question => initial
        dynamic_form = DynamicForm(json.dumps(data_with_default))
        question = [question for question in dynamic_form.questions if question.name == "test"][0]
        self.assertEqual(question.get_default_value(), data_with_default[0]["default_value"])

        # question with group questions
        group_user_input = {
            "test_group": {
                "type": "group",
                "user_input": {
                    "0": {
                        "test": "2",
                    },
                    "1": {
                        "test": "3",
                    },
                },
            }
        }
        group_data = [
            {
                "name": "test_group",
                "type": "group",
                "title": "This is a test group",
                "max_number": 2,
                "questions": [
                    {"name": "test", "type": "number", "title": "Pair of wafer trays", "max-width": 250},
                ],
            }
        ]
        dynamic_form = DynamicForm(json.dumps(group_data), initial_data=group_user_input)
        question: PostUsageGroupQuestion = [
            question for question in dynamic_form.questions if question.name == "test_group"
        ][0]
        for index, data in enumerate(list(group_user_input["test_group"]["user_input"].values())):
            question.load_sub_questions(index, data)
            sub_question = [question for question in question.sub_questions if question.initial_name == "test"][0]
            self.assertEqual(
                sub_question.get_default_value(), group_user_input["test_group"]["user_input"][str(index)]["test"]
            )

    def test_formula_number_field(self):
        data = [
            {"name": "test", "type": "number", "title": "Pair of wafer trays", "max-width": 250},
            {
                "name": "test_func",
                "type": "formula",
                "title": "test function",
                "formula": "test*2",
            },
        ]
        dynamic_form = DynamicForm(json.dumps(data))
        dynamic_form.validate(self.tool, "pre_usage_question")
        http_request = EmptyHttpRequest()
        http_request.POST = QueryDict(mutable=True)
        http_request.POST["df_test"] = "2"
        extracted_value = json.loads(dynamic_form.extract(http_request))
        self.assertEqual(extracted_value["test_func"]["user_input"], str(2 * 2))

    def test_formula_float_field(self):
        data = [
            {"name": "test", "type": "float", "title": "Pair of wafer trays", "max-width": 250},
            {
                "name": "test_func",
                "type": "formula",
                "title": "test function",
                "formula": "test*2",
            },
        ]
        dynamic_form = DynamicForm(json.dumps(data))
        dynamic_form.validate(self.tool, "pre_usage_question")
        http_request = EmptyHttpRequest()
        http_request.POST = QueryDict(mutable=True)
        http_request.POST["df_test"] = "2.0"
        extracted_value = json.loads(dynamic_form.extract(http_request))
        self.assertEqual(extracted_value["test_func"]["user_input"], str(2.0 * 2))

    def test_formula_zero(self):
        data = [
            {"name": "test", "type": "number", "title": "Pair of wafer trays", "max-width": 250},
            {
                "name": "test_func",
                "type": "formula",
                "title": "test function",
                "formula": "test*0",
            },
        ]
        dynamic_form = DynamicForm(json.dumps(data))
        dynamic_form.validate(self.tool, "pre_usage_question")
        http_request = EmptyHttpRequest()
        http_request.POST = QueryDict(mutable=True)
        http_request.POST["df_test"] = "2"
        extracted_value = json.loads(dynamic_form.extract(http_request))

        self.assertEqual(extracted_value["test_func"]["user_input"], str(0))

    def test_formula_zero_zero(self):
        data = [
            {"name": "test", "type": "number", "title": "Pair of wafer trays", "max-width": 250},
            {
                "name": "test_func",
                "type": "formula",
                "title": "test function",
                "formula": "test*0",
            },
        ]
        dynamic_form = DynamicForm(json.dumps(data))
        dynamic_form.validate(self.tool, "pre_usage_question")
        http_request = EmptyHttpRequest()
        http_request.POST = QueryDict(mutable=True)
        http_request.POST["df_test"] = "0"
        extracted_value = json.loads(dynamic_form.extract(http_request))

        self.assertEqual(extracted_value["test_func"]["user_input"], str(0))

    def test_formula_inside_group(self):
        data = [
            {
                "name": "test_group",
                "type": "group",
                "title": "This is a test group",
                "max_number": 2,
                "questions": [
                    {"name": "test", "type": "number", "title": "Pair of wafer trays", "max-width": 250},
                    {
                        "name": "test_func",
                        "type": "formula",
                        "title": "test function",
                        "formula": "test*0",
                    },
                ],
            }
        ]
        dynamic_form = DynamicForm(json.dumps(data))
        dynamic_form.validate(self.tool, "pre_usage_question")
        http_request = EmptyHttpRequest()
        http_request.POST = QueryDict(mutable=True)
        # We are simulating what the request data would look like. Formula questions will render a hidden, no value input
        http_request.POST["df_test"] = "2"
        http_request.POST["df_test_func"] = ""
        extracted_value = json.loads(dynamic_form.extract(http_request))
        self.assertEqual(extracted_value["test_group"]["user_input"]["0"]["test_func"], str(0))

    def test_formula_with_no_value(self):
        data = [
            {
                "name": "test_group",
                "type": "group",
                "title": "This is a test group",
                "max_number": 2,
                "questions": [
                    {"name": "test", "type": "number", "title": "Pair of wafer trays", "max-width": 250},
                    {
                        "name": "test_func",
                        "type": "formula",
                        "title": "test function",
                        "formula": "test*2",
                    },
                ],
            }
        ]
        dynamic_form = DynamicForm(json.dumps(data))
        dynamic_form.validate(self.tool, "pre_usage_question")
        http_request = EmptyHttpRequest()
        http_request.POST = QueryDict(mutable=True)
        # We are simulating what the request data would look like. Formula questions will render a hidden, no value input
        http_request.POST["df_test"] = ""
        http_request.POST["df_test_func"] = ""
        extracted_value = json.loads(dynamic_form.extract(http_request))
        self.assertEqual(extracted_value["test_group"]["user_input"]["0"]["test_func"], None)

    def test_formula_outside_group(self):
        data = [
            {
                "name": "test_group",
                "type": "group",
                "title": "This is a test group",
                "max_number": 2,
                "questions": [
                    {"name": "test", "type": "number", "title": "Pair of wafer trays", "max-width": 250},
                    {
                        "name": "test_func",
                        "type": "formula",
                        "title": "test function",
                        "formula": "test*0",
                    },
                ],
            },
            {
                "name": "test_group2",
                "type": "group",
                "title": "This is a test group2",
                "max_number": 2,
                "questions": [
                    {"name": "test2", "type": "number", "title": "Pair of wafer trays2", "max-width": 250},
                    {
                        "name": "test_func2",
                        "type": "formula",
                        "title": "test function2",
                        "formula": "test2*2",
                    },
                ],
            },
            {
                "name": "test_sum",
                "type": "formula",
                "title": "test function",
                "formula": "sum(test)",
            },
        ]
        dynamic_form = DynamicForm(json.dumps(data))
        dynamic_form.validate(self.tool, "pre_usage_question")
        http_request = EmptyHttpRequest()
        http_request.POST = QueryDict(mutable=True)
        # We are simulating what the request data would look like. Formula questions will render a hidden, no value input
        http_request.POST["df_test"] = "2"
        http_request.POST["df_test_2"] = "4"
        http_request.POST["df_test_func"] = ""
        extracted_value = json.loads(dynamic_form.extract(http_request))
        self.assertEqual(extracted_value["test_group"]["user_input"]["0"]["test_func"], str(0))
        self.assertEqual(extracted_value["test_sum"]["user_input"], str(6))

    def test_formula_outside_group_with_spaces(self):
        data = [
            {
                "name": "test_group",
                "type": "group",
                "title": "This is a test group",
                "max_number": 2,
                "questions": [
                    {"name": "test unit", "type": "number", "title": "Pair of wafer trays", "max-width": 250},
                    {
                        "name": "test_func",
                        "type": "formula",
                        "title": "test function",
                        "formula": "df_test_unit*0",
                    },
                ],
            },
            {
                "name": "test_group2",
                "type": "group",
                "title": "This is a test group2",
                "max_number": 2,
                "questions": [
                    {"name": "test2", "type": "number", "title": "Pair of wafer trays2", "max-width": 250},
                    {
                        "name": "test_func2",
                        "type": "formula",
                        "title": "test function2",
                        "formula": "test2*0",
                    },
                ],
            },
            {
                "name": "test_sum",
                "type": "formula",
                "title": "test function",
                "formula": "sum(df_test_unit)",
            },
        ]
        dynamic_form = DynamicForm(json.dumps(data))
        dynamic_form.validate(self.tool, "pre_usage_question")
        http_request = EmptyHttpRequest()
        http_request.POST = QueryDict(mutable=True)
        # We are simulating what the request data would look like. Formula questions will render a hidden, no value input
        http_request.POST["df_test_unit"] = "2"
        http_request.POST["df_test_unit_2"] = "4"
        http_request.POST["df_test_func"] = ""
        extracted_value = json.loads(dynamic_form.extract(http_request))
        self.assertEqual(extracted_value["test_group"]["user_input"]["0"]["test_func"], str(0))
        self.assertEqual(extracted_value["test_sum"]["user_input"], str(6))

    def test_formula_using_other_formula_with_missing_arg(self):
        data = [
            {
                "name": "test_group",
                "type": "group",
                "title": "This is a test group",
                "max_number": 2,
                "questions": [
                    {"name": "test", "type": "number", "title": "Pair of wafer trays", "max-width": 250},
                    {
                        "name": "test_func",
                        "type": "formula",
                        "title": "test function",
                        "formula": "test*2",
                    },
                ],
            },
            {
                "name": "test_group2",
                "type": "group",
                "title": "This is a test group2",
                "max_number": 2,
                "questions": [
                    {"name": "test2", "type": "number", "title": "Pair of wafer trays2", "max-width": 250},
                    {
                        "name": "test_func2",
                        "type": "formula",
                        "title": "test function2",
                        "formula": "test2*4",
                    },
                ],
            },
            {
                "name": "test_sum",
                "type": "formula",
                "title": "test function",
                "formula": "sum(test_func) + sum(test_func2)",
            },
        ]
        dynamic_form = DynamicForm(json.dumps(data))
        dynamic_form.validate(self.tool, "pre_usage_question")
        http_request = EmptyHttpRequest()
        http_request.POST = QueryDict(mutable=True)
        # We are simulating what the request data would look like. Formula questions will render a hidden, no value input
        http_request.POST["df_test"] = "2"
        http_request.POST["df_test_2"] = "4"
        http_request.POST["df_test_func"] = ""
        http_request.POST["df_test_func2"] = ""
        http_request.POST["df_test_sum"] = ""
        extracted_value = json.loads(dynamic_form.extract(http_request))
        self.assertEqual(extracted_value["test_group"]["user_input"]["0"]["test_func"], str(4))
        self.assertEqual(extracted_value["test_sum"]["user_input"], str(4))

    def test_formula_using_other_formula(self):
        data = [
            {
                "name": "test_group",
                "type": "group",
                "title": "This is a test group",
                "max_number": 2,
                "questions": [
                    {"name": "test", "type": "number", "title": "Pair of wafer trays", "max-width": 250},
                    {
                        "name": "test_func",
                        "type": "formula",
                        "title": "test function",
                        "formula": "test*2",
                    },
                ],
            },
            {
                "name": "test_group2",
                "type": "group",
                "title": "This is a test group2",
                "max_number": 2,
                "questions": [
                    {"name": "test2", "type": "number", "title": "Pair of wafer trays2", "max-width": 250},
                    {
                        "name": "test_func2",
                        "type": "formula",
                        "title": "test function2",
                        "formula": "test2*4",
                    },
                ],
            },
            {
                "name": "test_sum",
                "type": "formula",
                "title": "test function",
                "formula": "sum(test_func) + sum(test_func2)",
            },
        ]
        dynamic_form = DynamicForm(json.dumps(data))
        dynamic_form.validate(self.tool, "pre_usage_question")
        http_request = EmptyHttpRequest()
        http_request.POST = QueryDict(mutable=True)
        # We are simulating what the request data would look like. Formula questions will render a hidden, no value input
        http_request.POST["df_test"] = "2"
        http_request.POST["df_test_2"] = "4"
        http_request.POST["df_test2"] = "3"
        http_request.POST["df_test2_2"] = "6"
        http_request.POST["df_test_func"] = ""
        http_request.POST["df_test_func_2"] = ""
        http_request.POST["df_test_func2"] = ""
        http_request.POST["df_test_func2_2"] = ""
        http_request.POST["df_test_sum"] = ""
        # Total = sum(test_func) + sum(test_func2) = sum(tests[]*2) + sum(test2[]*4)
        # = sum(2*2, 4*2) + sum(3*4, 6*4) = sum(4, 8) + sum(12, 24) = 12 + 36 = 48
        extracted_value = json.loads(dynamic_form.extract(http_request))
        self.assertEqual(extracted_value["test_group"]["user_input"]["0"]["test_func"], str(4))
        self.assertEqual(extracted_value["test_group"]["user_input"]["2"]["test_func"], str(8))
        self.assertEqual(extracted_value["test_group2"]["user_input"]["0"]["test_func2"], str(12))
        self.assertEqual(extracted_value["test_group2"]["user_input"]["2"]["test_func2"], str(24))
        self.assertEqual(extracted_value["test_sum"]["user_input"], str(48))

    # Closes the attribute or textarea the answer is rendered in, then tries to inject a script
    malicious_answer = """'"></textarea><script>alert("xss")</script>"""

    def _questions_of_all_types(self) -> list[dict]:
        choices = {"choices": ["a", "b"]}
        return [
            {"name": "q_textbox", "type": "textbox", "title": "Textbox"},
            {"name": "q_textarea", "type": "textarea", "title": "Textarea"},
            {"name": "q_number", "type": "number", "title": "Number"},
            {"name": "q_float", "type": "float", "title": "Float"},
            {"name": "q_radio", "type": "radio", "title": "Radio", **choices},
            {"name": "q_checkbox", "type": "checkbox", "title": "Checkbox", **choices},
            {"name": "q_dropdown", "type": "dropdown", "title": "Dropdown", **choices},
            {"name": "q_rating", "type": "rating", "title": "Rating"},
            {"name": "q_formula", "type": "formula", "title": "Formula", "formula": "1", "show_formula_preview": True},
        ]

    def _assert_malicious_answer_escaped(self, rendered: str, question_type: str):
        self.assertNotIn("<script>alert(", rendered)
        self.assertNotIn(self.malicious_answer, rendered)
        # these types render the answer itself, so it should be there but escaped
        if question_type in ["textbox", "textarea", "number", "float", "formula"]:
            self.assertIn(escape(self.malicious_answer), rendered)

    def test_initial_data_is_escaped_when_rendered(self):
        for question in self._questions_of_all_types():
            for readonly in [False, True]:
                with self.subTest(type=question["type"], readonly=readonly):
                    question_data = {**question, "readonly": readonly}
                    initial_data = {question["name"]: {**question_data, "user_input": self.malicious_answer}}
                    form = DynamicForm(json.dumps([question_data]), initial_data=initial_data)
                    self._assert_malicious_answer_escaped(
                        form.render(self.tool, "pre_usage_question"), question["type"]
                    )

    def test_group_initial_data_is_escaped_when_rendered(self):
        for question in self._questions_of_all_types():
            with self.subTest(type=question["type"]):
                group = {"name": "q_group", "type": "group", "title": "Group", "max_number": 3, "questions": [question]}
                rows = {"0": {question["name"]: self.malicious_answer}, "1": {question["name"]: self.malicious_answer}}
                initial_data = {"q_group": {**group, "user_input": rows}}
                form = DynamicForm(json.dumps([group]), initial_data=initial_data)
                self._assert_malicious_answer_escaped(form.render(self.tool, "pre_usage_question"), question["type"])

    def test_readonly_dropdown_escapes_choice_and_still_matches(self):
        question = {"name": "q", "type": "dropdown", "title": "Q", "choices": ['5" & up', "other"], "readonly": True}
        form = DynamicForm(json.dumps([question]), initial_data={"q": {**question, "user_input": '5" & up'}})
        rendered = form.render(self.tool, "pre_usage_question")
        self.assertIn('<input type="hidden" name="df_q" value="5&quot; &amp; up">', rendered)

    def test_escaping_does_not_change_extracted_initial_data(self):
        question = {"name": "q", "type": "textbox", "title": "Q"}
        answer = 'R&D <5" wafer'
        initial_data = {"q": {**question, "user_input": answer}}
        extracted = DynamicForm(json.dumps([question])).extract_with_initial_data(initial_data)
        self.assertEqual(json.loads(extracted)["q"]["user_input"], answer)

    def test_rating_initial_data(self):
        question = {"name": "q", "type": "rating", "title": "Q"}
        for answer, expected in [("3", "3"), ("invalid", "")]:
            with self.subTest(answer=answer):
                form = DynamicForm(json.dumps([question]), initial_data={"q": {**question, "user_input": answer}})
                rendered = form.render(self.tool, "pre_usage_question")
                self.assertIn(f'tabindex="-1" value="{expected}"', rendered)
                self.assertIn(f"var currentRating = {expected or 0};", rendered)
