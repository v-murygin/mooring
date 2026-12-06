import pytest

from wm_agent.adapters.classify import error_class


@pytest.mark.parametrize(("text", "found"), [
    ("You hit your weekly limit.", "limit"),
    ("You hit your free usage limit.", "limit"),
    ("You've hit the rate limit for your plan.", "limit"),
    ("You exceeded your current quota, please check your plan", "limit"),
    ("401 Unauthorized", "auth"),
    ("Not logged in. Please run codex login", "auth"),
    ("Rate limit exceeded, retry in 2s", "transient"),
    ("Overloaded", "transient"),
    ("Invalid params: model not found", "fatal"),
    ("The 'x' model is not supported when using Codex with a ChatGPT account.", "fatal"),
    ("", "fatal"),
])
def test_phrase_table(text, found):
    assert error_class(text) == found


def test_a_limit_wins_over_the_rest():
    assert error_class("Unauthorized: usage limit reached, rate limit") == "limit"
    assert error_class("unauthorized after timeout") == "auth"
