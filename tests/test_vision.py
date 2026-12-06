import base64
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import anthropic
import pytest

from stale_check import vision
from stale_check.browser import Page
from stale_check.sources import Verdict

CLOSED_ANSWER = {
    "status": "closed",
    "evidence_text": "Applications closed",
    "reason": "banner says applications closed",
}


class FakeMessages:
    def __init__(self, answer: str, input_tokens: int = 1500, output_tokens: int = 40) -> None:
        self.answer = answer
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.created: list[dict[str, Any]] = []
        self.counted: list[dict[str, Any]] = []

    def create(self, **request: Any) -> SimpleNamespace:
        self.created.append(request)
        return SimpleNamespace(
            content=[
                SimpleNamespace(type="thinking", thinking=""),
                SimpleNamespace(type="text", text=self.answer),
            ],
            usage=SimpleNamespace(input_tokens=self.input_tokens, output_tokens=self.output_tokens),
        )

    def count_tokens(self, **request: Any) -> SimpleNamespace:
        self.counted.append(request)
        return SimpleNamespace(input_tokens=self.input_tokens)


def fake_client(messages: FakeMessages) -> anthropic.Anthropic:
    return cast(anthropic.Anthropic, SimpleNamespace(messages=messages))


def make_page(text: str = "Senior Python Developer", viewport: bytes = b"jpeg-bytes") -> Page:
    return Page(200, "https://example.com/job/1", text, "<html></html>", None, viewport)


def test_closed_answer_becomes_a_verdict_with_token_counts() -> None:
    messages = FakeMessages(json.dumps(CLOSED_ANSWER), input_tokens=1500, output_tokens=40)

    verdict, input_tokens, output_tokens = vision.ask(make_page(), fake_client(messages))

    assert verdict == Verdict("closed", "banner says applications closed", 0.6)
    assert (input_tokens, output_tokens) == (1500, 40)


def test_open_answer_becomes_an_open_verdict() -> None:
    answer = {"status": "open", "evidence_text": "Apply now", "reason": "apply button is active"}
    messages = FakeMessages(json.dumps(answer))

    verdict, _, _ = vision.ask(make_page(), fake_client(messages))

    assert verdict == Verdict("open", "apply button is active", 0.6)


def test_unknown_answer_has_no_confidence() -> None:
    answer = {"status": "unknown", "evidence_text": "", "reason": "login wall"}
    messages = FakeMessages(json.dumps(answer))

    verdict, _, _ = vision.ask(make_page(), fake_client(messages))

    assert verdict == Verdict("unknown", "login wall", 0.0)


def test_request_uses_haiku_low_effort_schema_one_image_and_short_text() -> None:
    messages = FakeMessages(json.dumps(CLOSED_ANSWER))
    page = make_page(text="x" * 5000, viewport=b"\xff\xd8 first screen")

    vision.ask(page, fake_client(messages))

    (request,) = messages.created
    assert request["model"] == "claude-haiku-5-5"
    assert request["output_config"]["effort"] == "low"
    schema = request["output_config"]["format"]["schema"]
    assert request["output_config"]["format"]["type"] == "json_schema"
    assert schema["properties"]["status"]["enum"] == ["open", "closed", "unknown"]
    assert set(schema["required"]) == {"status", "evidence_text", "reason"}
    (message,) = request["messages"]
    images = [block for block in message["content"] if block["type"] == "image"]
    texts = [block["text"] for block in message["content"] if block["type"] == "text"]
    assert len(images) == 1
    assert images[0]["source"]["media_type"] == "image/jpeg"
    assert base64.b64decode(images[0]["source"]["data"]) == b"\xff\xd8 first screen"
    assert "x" * 3000 in "".join(texts)
    assert "x" * 3001 not in "".join(texts)


def test_no_client_means_vision_unavailable() -> None:
    result = vision.ask(make_page(), None)

    assert result == (Verdict("unknown", "vision unavailable", 0.0), 0, 0)


@pytest.mark.parametrize(
    "answer",
    ["not json at all", json.dumps({**CLOSED_ANSWER, "status": "maybe"}), "{}", ""],
)
def test_unusable_answer_is_unknown_never_closed(answer: str) -> None:
    messages = FakeMessages(answer, input_tokens=900, output_tokens=12)

    verdict, input_tokens, output_tokens = vision.ask(make_page(), fake_client(messages))

    assert verdict.status == "unknown"
    assert verdict.confidence == 0.0
    assert (input_tokens, output_tokens) == (900, 12)


def test_cost_uses_haiku_prices() -> None:
    assert vision.cost_usd(1_000_000, 1_000_000) == pytest.approx(0.60)
    assert vision.cost_usd(1500, 40) == pytest.approx(0.00017)


def test_measure_counts_tokens_of_the_saved_screenshot(tmp_path: Path) -> None:
    jpg = tmp_path / "shot.jpg"
    jpg.write_bytes(b"\xff\xd8 saved screenshot")
    messages = FakeMessages("", input_tokens=1800)

    input_tokens, cost = vision.measure(jpg, fake_client(messages))

    assert input_tokens == 1800
    assert cost == pytest.approx(vision.cost_usd(1800, vision.ASSUMED_OUTPUT_TOKENS))
    (request,) = messages.counted
    assert request["model"] == "claude-haiku-5-5"
    images = [block for block in request["messages"][0]["content"] if block["type"] == "image"]
    assert base64.b64decode(images[0]["source"]["data"]) == b"\xff\xd8 saved screenshot"
