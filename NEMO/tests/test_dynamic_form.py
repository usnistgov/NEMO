import json

from django.http import QueryDict
from django.test import TestCase

from NEMO.exceptions import RequiredUnansweredQuestionsException
from NEMO.models import Tool
from NEMO.tests.test_utilities import NEMOTestCaseMixin
from NEMO.utilities import EmptyHttpRequest
from NEMO.widgets.dynamic_form import DynamicForm, PostUsageGroupQuestion


class TestDynamicForm(NEMOTestCaseMixin, TestCase):

    def setUp(self):
        self.tool = Tool.objects.create()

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
