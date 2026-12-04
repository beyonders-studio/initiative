"""What a plug-in's setup may ask, and what answers Initiative lets through.

Pure functions: no database. The routes that call them, and who may, are held
in ``guild_plugin_connections_test``.
"""

import pytest

from app.core.messages import GuildPluginMessages
from app.services.tenant.plugin_config import PluginConfigError
from app.services.tenant.plugin_connection_setup import (
    MAX_SETUP_OPTIONS,
    MAX_SETUP_QUESTIONS,
    MAX_SETUP_STEPS,
    MAX_SETUP_TEXT_LENGTH,
    MAX_SETUP_VALUE_LENGTH,
    SetupAnswerError,
    check_answers,
    parse_setup,
)


def _question(key: str = "main", **extra) -> dict:
    return {
        "key": key,
        "label": {"en": "Main Street"},
        "options": [
            {"value": "new", "label": {"en": "A new location"}},
            {"value": "none", "label": {"en": "Nothing"}},
        ],
        **extra,
    }


def _setup(*steps: dict) -> dict:
    return {"steps": list(steps), "submit": {"en": "Sync now"}}


def test_a_setup_is_drawn_as_the_plugin_says_it():
    drawn = parse_setup(
        _setup(
            {"title": {"en": "What syncing does"}, "text": {"en": "It syncs."}},
            {"title": {"en": "Locations"}, "questions": [_question(value="new")]},
        )
    )
    assert drawn.submit == {"en": "Sync now"}
    first, second = drawn.steps
    assert first.text == {"en": "It syncs."}
    assert first.questions == []
    [question] = second.questions
    assert question.value == "new"
    assert [option.value for option in question.options] == ["new", "none"]

    # Nothing left to set up: no steps, and nothing on a button.
    nothing = parse_setup({"steps": []})
    assert nothing.steps == []
    assert nothing.submit is None


@pytest.mark.parametrize(
    "answer",
    [
        {},
        {"refuse": True},
        {"steps": "one"},
        # More than the contract allows.
        _setup(*({"title": {"en": "A step"}} for _ in range(MAX_SETUP_STEPS + 1))),
        _setup(
            {
                "title": {"en": "Many"},
                "questions": [
                    _question(f"q{index}") for index in range(MAX_SETUP_QUESTIONS + 1)
                ],
            }
        ),
        _setup(
            {
                "title": {"en": "Wide"},
                "questions": [
                    _question(
                        options=[
                            {"value": f"v{index}", "label": {"en": "V"}}
                            for index in range(MAX_SETUP_OPTIONS + 1)
                        ]
                    )
                ],
            }
        ),
        _setup(
            {"title": {"en": "Long"}, "text": {"en": "x" * (MAX_SETUP_TEXT_LENGTH + 1)}}
        ),
        _setup(
            {
                "title": {"en": "Long key"},
                "questions": [_question("k" * (MAX_SETUP_VALUE_LENGTH + 1))],
            }
        ),
        # A key asked twice, a suggestion it does not offer, no options.
        _setup({"title": {"en": "Twice"}, "questions": [_question(), _question()]}),
        _setup({"title": {"en": "Odd"}, "questions": [_question(value="elsewhere")]}),
        _setup({"title": {"en": "Empty"}, "questions": [_question(options=[])]}),
        # A step with no title, and steps with nothing on the last button.
        _setup({"text": {"en": "Untitled"}}),
        {"steps": [{"title": {"en": "A step"}}]},
    ],
)
def test_a_setup_this_build_cannot_draw_is_refused(answer):
    with pytest.raises(SetupAnswerError):
        parse_setup(answer)


def test_answers_are_only_what_the_setup_asks():
    offered = parse_setup(
        _setup({"title": {"en": "Locations"}, "questions": [_question()]})
    )
    check_answers(offered, {"main": "none"})
    check_answers(offered, {})
    for answers in (
        {"main": "elsewhere"},
        {"other": "new"},
        {"main": "new", "x": "new"},
    ):
        with pytest.raises(PluginConfigError) as refused:
            check_answers(offered, answers)
        assert refused.value.code == GuildPluginMessages.SETUP_ANSWERS_INVALID
    # A setup with nothing left to ask takes no answers at all.
    with pytest.raises(PluginConfigError):
        check_answers(parse_setup({"steps": []}), {})
