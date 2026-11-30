from types import SimpleNamespace

import pytest

from ai_feedback.settings import (
    DEFAULT_AI_ALLOWED_INPUTS,
    LEGACY_FEEDBACK_PROMPT_ID,
    build_allowed_feedback_context,
    get_enabled_feedback_prompt,
    normalize_allowed_inputs,
    normalize_feedback_prompts,
    normalize_non_negative_int,
    serialize_assignment_ai_settings,
    split_ai_settings_payload,
    update_assignment_ai_settings,
)


def test_normalize_feedback_prompts_returns_default_prompt_set():
    prompts = normalize_feedback_prompts(None)

    assert [prompt["id"] for prompt in prompts] == [
        "check_correctness",
        "debug_failed_tests",
        "review_edge_cases",
        "explain_runtime_errors",
        "review_code_style",
        "suggest_algorithmic_improvements",
        "check_code_syntax",
        "compare_to_optimal_solution",
        "personalized_feedback",
    ]
    assert all(prompt["enabled"] is True for prompt in prompts)
    assert all(prompt["title"] for prompt in prompts)
    assert all(prompt["prompt"] for prompt in prompts)


def test_normalize_feedback_prompts_preserves_legacy_single_prompt():
    prompts = normalize_feedback_prompts(None, legacy_prompt="Focus on recursion.")

    assert prompts == [
        {
            "id": LEGACY_FEEDBACK_PROMPT_ID,
            "title": "Custom Feedback",
            "prompt": "Focus on recursion.",
            "enabled": True,
        }
    ]


def test_update_assignment_ai_settings_rejects_empty_prompt_title():
    assignment = SimpleNamespace(ai_feedback_prompts=None, ai_allowed_inputs=None)

    with pytest.raises(ValueError, match="Prompt title is required"):
        update_assignment_ai_settings(
            assignment,
            {
                "feedback_prompts": [
                    {
                        "id": "debug",
                        "title": "",
                        "prompt": "Explain failed tests.",
                        "enabled": True,
                    }
                ],
                "allowed_inputs": DEFAULT_AI_ALLOWED_INPUTS,
            },
        )


def test_get_enabled_feedback_prompt_uses_requested_enabled_prompt():
    assignment = SimpleNamespace(
        ai_feedback_prompt=None,
        ai_feedback_prompts=[
            {
                "id": "disabled_prompt",
                "title": "Disabled",
                "prompt": "Do not use this.",
                "enabled": False,
            },
            {
                "id": "debug_failed_tests",
                "title": "Debug Failed Tests",
                "prompt": "Explain failed tests.",
                "enabled": True,
            },
        ],
    )

    prompt = get_enabled_feedback_prompt(assignment, "debug_failed_tests")

    assert prompt["title"] == "Debug Failed Tests"
    assert prompt["prompt"] == "Explain failed tests."


def test_get_enabled_feedback_prompt_rejects_disabled_prompt():
    assignment = SimpleNamespace(
        ai_feedback_prompt=None,
        ai_feedback_prompts=[
            {
                "id": "debug_failed_tests",
                "title": "Debug Failed Tests",
                "prompt": "Explain failed tests.",
                "enabled": False,
            }
        ],
    )

    with pytest.raises(ValueError, match="not enabled"):
        get_enabled_feedback_prompt(assignment, "debug_failed_tests")


def test_normalize_allowed_inputs_merges_defaults_and_booleans():
    allowed_inputs = normalize_allowed_inputs(
        {
            "student_code": False,
            "test_cases": True,
            "unknown": True,
        }
    )

    assert allowed_inputs == {
        "assignment_description": True,
        "student_code": False,
        "test_results": True,
        "test_cases": True,
        "student_output": True,
        "submission_history": True,
    }


def test_split_ai_settings_payload_separates_settings_without_mutating_source():
    payload = {
        "name": "Loops",
        "course_id": "course-1",
        "ai_feedback_enabled": True,
        "feedback_prompts": [
            {
                "id": "debug",
                "title": "Debug",
                "prompt": "Explain failed tests.",
                "enabled": True,
            }
        ],
        "allowed_inputs": {"student_code": False},
    }

    assignment_payload, ai_settings_payload = split_ai_settings_payload(payload)

    assert assignment_payload == {
        "name": "Loops",
        "course_id": "course-1",
    }
    assert ai_settings_payload == {
        "ai_feedback_enabled": True,
        "feedback_prompts": payload["feedback_prompts"],
        "allowed_inputs": {"student_code": False},
    }
    assert "feedback_prompts" in payload


def test_split_ai_settings_payload_separates_usage_limit_settings():
    payload = {
        "name": "Loops",
        "ai_feedback_max_requests": 3,
        "ai_feedback_wait_seconds": 60,
        "ai_feedback_api_key": "assignment-key",
    }

    assignment_payload, ai_settings_payload = split_ai_settings_payload(payload)

    assert assignment_payload == {"name": "Loops"}
    assert ai_settings_payload == {
        "ai_feedback_max_requests": 3,
        "ai_feedback_wait_seconds": 60,
        "ai_feedback_api_key": "assignment-key",
    }


def test_build_allowed_feedback_context_excludes_unapproved_code_and_outputs():
    assignment = SimpleNamespace(
        name="Recursion Lab",
        description="Practice recursive functions.",
        ai_allowed_inputs={
            "assignment_description": True,
            "student_code": False,
            "test_results": True,
            "test_cases": False,
            "student_output": False,
            "submission_history": False,
        },
    )

    context = build_allowed_feedback_context(
        assignment=assignment,
        code_text="print('secret implementation')",
        autograder_results={
            "tests": [
                {
                    "name": "base case",
                    "status": "failed",
                    "score": 0,
                    "max_score": 1,
                    "input": "3",
                    "expected_output": "6",
                    "output": "0",
                }
            ],
            "score": 0,
            "output": "student stdout",
        },
        submission_history="Previous issue with recursion",
    )

    rendered = "\n".join(context.values())

    assert "Practice recursive functions." in rendered
    assert "base case" in rendered
    assert "print('secret implementation')" not in rendered
    assert "expected_output" not in rendered
    assert "student stdout" not in rendered
    assert "Previous issue with recursion" not in rendered
    assert '"output"' not in context["test_results"]


def test_build_allowed_feedback_context_includes_submission_history_when_allowed():
    assignment = SimpleNamespace(
        name="Recursion Lab",
        description="Practice recursive functions.",
        ai_allowed_inputs={"submission_history": True},
    )

    context = build_allowed_feedback_context(
        assignment=assignment,
        submission_history="Submission one: missed base case",
    )

    assert context["submission_history"] == "Submission one: missed base case"


def test_build_allowed_feedback_context_redacts_hidden_test_details():
    assignment = SimpleNamespace(
        name="Edge Case Lab",
        description="Handle edge cases.",
        ai_allowed_inputs={
            "assignment_description": True,
            "student_code": True,
            "test_results": True,
            "test_cases": True,
            "student_output": True,
        },
    )

    context = build_allowed_feedback_context(
        assignment=assignment,
        code_text="print('hello')",
        autograder_results={
            "tests": [
                {
                    "name": "secret empty input",
                    "status": "failed",
                    "score": 0,
                    "max_score": 1,
                    "visibility": "hidden",
                    "input": "",
                    "expected_output": "0",
                    "output": "Traceback",
                },
                {
                    "name": "public base case",
                    "status": "passed",
                    "score": 1,
                    "max_score": 1,
                    "visibility": "visible",
                    "input": "1",
                    "expected_output": "1",
                    "output": "1",
                },
            ],
        },
    )

    rendered_results = context["test_results"]

    assert "Hidden test" in rendered_results
    assert "secret empty input" not in rendered_results
    assert "Traceback" not in rendered_results
    assert "public base case" in rendered_results
    assert '"expected_output": "1"' in rendered_results


def test_serialize_assignment_ai_settings_combines_existing_model_and_feedback_settings():
    assignment = SimpleNamespace(
        ai_feedback_enabled=True,
        use_course_ai_default=False,
        ai_feedback_provider="gemini",
        ai_feedback_model="gemini-1.5-flash",
        ai_feedback_api_key="encrypted-assignment-key",
        ai_feedback_prompt=None,
        ai_feedback_prompts=[
            {
                "id": "edge_cases",
                "title": "Edge Cases",
                "prompt": "Review edge cases.",
                "enabled": True,
            }
        ],
        ai_feedback_temperature=0.3,
        ai_feedback_style="balanced",
        ai_feedback_max_requests=5,
        ai_feedback_wait_seconds=120,
        ai_allowed_inputs={"student_code": False},
    )

    settings = serialize_assignment_ai_settings(assignment)

    assert settings["ai_feedback_enabled"] is True
    assert settings["use_course_ai_default"] is False
    assert settings["ai_feedback_provider"] == "gemini"
    assert settings["ai_feedback_model"] == "gemini-1.5-flash"
    assert settings["ai_feedback_prompts"][0]["id"] == "edge_cases"
    assert settings["ai_allowed_inputs"]["student_code"] is False
    assert settings["has_assignment_ai_key"] is True
    assert "ai_feedback_api_key" not in settings
    assert "feedback_prompts" not in settings
    assert "allowed_inputs" not in settings
    assert settings["ai_feedback_max_requests"] == 5
    assert settings["ai_feedback_wait_seconds"] == 120


def test_serialize_assignment_ai_settings_defaults_wait_seconds_to_zero():
    assignment = SimpleNamespace(
        ai_feedback_prompts=None,
        ai_feedback_prompt=None,
        ai_allowed_inputs=None,
        ai_feedback_wait_seconds=None,
    )

    settings = serialize_assignment_ai_settings(assignment)

    assert settings["ai_feedback_max_requests"] is None
    assert settings["ai_feedback_wait_seconds"] == 0


def test_update_assignment_ai_settings_saves_usage_limit_settings():
    assignment = SimpleNamespace(
        use_course_ai_default=True,
        ai_feedback_provider="openai",
        ai_feedback_model="gpt-4o-mini",
        ai_feedback_max_requests=None,
        ai_feedback_wait_seconds=0,
    )

    update_assignment_ai_settings(
        assignment,
        {
            "ai_feedback_max_requests": 3,
            "ai_feedback_wait_seconds": 300,
        },
    )

    assert assignment.ai_feedback_max_requests == 3
    assert assignment.ai_feedback_wait_seconds == 300


def test_update_assignment_ai_settings_encrypts_assignment_api_key(mocker):
    assignment = SimpleNamespace(
        use_course_ai_default=False,
        ai_feedback_provider="gemini",
        ai_feedback_model="gemini-1.5-flash",
        ai_feedback_api_key="",
    )
    mock_encrypt = mocker.patch(
        "ai_feedback.settings.encrypt_api_key",
        return_value="encrypted-assignment-key",
    )

    update_assignment_ai_settings(
        assignment,
        {
            "use_course_ai_default": False,
            "ai_feedback_api_key": "plain-assignment-key",
        },
    )

    assert assignment.ai_feedback_api_key == "encrypted-assignment-key"
    mock_encrypt.assert_called_once_with("plain-assignment-key")


def test_update_assignment_ai_settings_keeps_existing_key_when_blank_is_submitted(mocker):
    assignment = SimpleNamespace(
        use_course_ai_default=False,
        ai_feedback_provider="gemini",
        ai_feedback_model="gemini-1.5-flash",
        ai_feedback_api_key="encrypted-existing-key",
    )
    mock_encrypt = mocker.patch("ai_feedback.settings.encrypt_api_key")

    update_assignment_ai_settings(
        assignment,
        {
            "use_course_ai_default": False,
            "ai_feedback_api_key": "   ",
        },
    )

    assert assignment.ai_feedback_api_key == "encrypted-existing-key"
    mock_encrypt.assert_not_called()


def test_update_assignment_ai_settings_clears_existing_key_when_provider_changes_without_new_key(mocker):
    assignment = SimpleNamespace(
        use_course_ai_default=False,
        ai_feedback_provider="gemini",
        ai_feedback_model="gemini-1.5-flash",
        ai_feedback_api_key="encrypted-existing-gemini-key",
    )
    mock_encrypt = mocker.patch("ai_feedback.settings.encrypt_api_key")

    update_assignment_ai_settings(
        assignment,
        {
            "use_course_ai_default": False,
            "ai_feedback_provider": "claude",
            "ai_feedback_model": "claude-3-5-sonnet-20241022",
            "ai_feedback_api_key": "   ",
        },
    )

    assert assignment.ai_feedback_provider == "claude"
    assert assignment.ai_feedback_model == "claude-3-5-sonnet-20241022"
    assert assignment.ai_feedback_api_key == ""
    mock_encrypt.assert_not_called()


def test_update_assignment_ai_settings_clears_assignment_key_when_using_course_default():
    assignment = SimpleNamespace(
        use_course_ai_default=False,
        ai_feedback_provider="gemini",
        ai_feedback_model="gemini-1.5-flash",
        ai_feedback_api_key="encrypted-existing-key",
    )

    update_assignment_ai_settings(
        assignment,
        {
            "use_course_ai_default": True,
        },
    )

    assert assignment.ai_feedback_api_key == ""


def test_update_assignment_ai_settings_allows_unlimited_max_requests():
    assignment = SimpleNamespace(
        use_course_ai_default=True,
        ai_feedback_provider=None,
        ai_feedback_model=None,
        ai_feedback_max_requests=3,
        ai_feedback_wait_seconds=0,
    )

    update_assignment_ai_settings(assignment, {"ai_feedback_max_requests": None})

    assert assignment.ai_feedback_max_requests is None


@pytest.mark.parametrize("value", [-1, "3", True, 1.5])
def test_update_assignment_ai_settings_rejects_invalid_max_requests(value):
    assignment = SimpleNamespace(
        use_course_ai_default=True,
        ai_feedback_provider=None,
        ai_feedback_model=None,
    )

    with pytest.raises(
        ValueError,
        match="ai_feedback_max_requests must be a non-negative integer",
    ):
        update_assignment_ai_settings(
            assignment,
            {"ai_feedback_max_requests": value},
        )


def test_update_assignment_ai_settings_rejects_excessive_max_requests():
    assignment = SimpleNamespace(
        use_course_ai_default=True,
        ai_feedback_provider=None,
        ai_feedback_model=None,
    )

    with pytest.raises(
        ValueError,
        match="ai_feedback_max_requests must be less than or equal to 1000",
    ):
        update_assignment_ai_settings(
            assignment,
            {"ai_feedback_max_requests": 1001},
        )


@pytest.mark.parametrize("value", [-1, "60", False, 1.5, None])
def test_update_assignment_ai_settings_rejects_invalid_wait_seconds(value):
    assignment = SimpleNamespace(
        use_course_ai_default=True,
        ai_feedback_provider=None,
        ai_feedback_model=None,
    )

    with pytest.raises(
        ValueError,
        match="ai_feedback_wait_seconds must be a non-negative integer",
    ):
        update_assignment_ai_settings(
            assignment,
            {"ai_feedback_wait_seconds": value},
        )


def test_normalize_non_negative_int_allows_zero_and_positive_values():
    assert normalize_non_negative_int(0, "field") == 0
    assert normalize_non_negative_int(10, "field") == 10


def _custom_ai_assignment(**overrides):
    values = {
        "use_course_ai_default": False,
        "ai_feedback_provider": "openai",
        "ai_feedback_model": "gpt-4o-mini",
        "ai_feedback_api_key": "",
        "ai_feedback_vertex_location": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_update_assignment_ai_settings_rejects_unsupported_vertex_model(monkeypatch):
    monkeypatch.delenv("VERTEX_AI_MODELS", raising=False)
    assignment = _custom_ai_assignment()

    with pytest.raises(ValueError, match="not supported"):
        update_assignment_ai_settings(
            assignment,
            {
                "use_course_ai_default": False,
                "ai_feedback_provider": "gemini_vertex",
                "ai_feedback_model": "gemini-1.5-pro",
            },
        )


def test_update_assignment_ai_settings_accepts_supported_vertex_model(monkeypatch):
    monkeypatch.delenv("VERTEX_AI_MODELS", raising=False)
    assignment = _custom_ai_assignment()

    update_assignment_ai_settings(
        assignment,
        {
            "use_course_ai_default": False,
            "ai_feedback_provider": "gemini_vertex",
            "ai_feedback_model": "gemini-2.5-flash-lite",
        },
    )

    assert assignment.ai_feedback_provider == "gemini_vertex"
    assert assignment.ai_feedback_model == "gemini-2.5-flash-lite"


def test_update_assignment_ai_settings_rejects_blocked_gemini_model():
    assignment = _custom_ai_assignment()

    with pytest.raises(ValueError, match="not supported"):
        update_assignment_ai_settings(
            assignment,
            {
                "use_course_ai_default": False,
                "ai_feedback_provider": "gemini",
                "ai_feedback_model": "gemini-2.0-flash",
            },
        )


def test_update_assignment_ai_settings_skips_model_check_when_model_untouched():
    assignment = _custom_ai_assignment(
        ai_feedback_provider="gemini_vertex",
        ai_feedback_model="gemini-1.5-pro",
    )

    update_assignment_ai_settings(
        assignment,
        {"use_course_ai_default": False, "ai_feedback_wait_seconds": 60},
    )

    assert assignment.ai_feedback_model == "gemini-1.5-pro"


def test_feedback_context_names_the_programming_language():
    from types import SimpleNamespace
    from ai_feedback.settings import build_allowed_feedback_context, render_feedback_context

    assignment = SimpleNamespace(language="java", ai_allowed_inputs=None, description="", name="A4")
    context = build_allowed_feedback_context(assignment, code_text="class Main {}")

    assert context["programming_language"] == "Java"
    assert render_feedback_context(context).startswith("Programming language:\nJava")
