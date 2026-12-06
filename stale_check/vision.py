import argparse
import base64
import json
from pathlib import Path
from typing import Any

import anthropic

from stale_check.browser import Page
from stale_check.sources import Verdict

MODEL = "claude-haiku-5-5"
MAX_OUTPUT_TOKENS = 2048
TEXT_LIMIT = 3000
VISION_CONFIDENCE = 0.6
INPUT_USD_PER_MILLION = 0.10
OUTPUT_USD_PER_MILLION = 0.50
ASSUMED_OUTPUT_TOKENS = 200
STATUSES = ("open", "closed", "unknown")
PROMPT = (
    "Is this job posting still accepting applications? "
    "Answer unknown if the page is a login wall, captcha, or error."
)
SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": list(STATUSES)},
        "evidence_text": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["status", "evidence_text", "reason"],
    "additionalProperties": False,
}


def cost_usd(input_tokens: int, output_tokens: int) -> float:
    return (
        input_tokens * INPUT_USD_PER_MILLION + output_tokens * OUTPUT_USD_PER_MILLION
    ) / 1_000_000


def build_request(viewport: bytes, text: str) -> dict[str, Any]:
    image = {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": base64.standard_b64encode(viewport).decode("ascii"),
        },
    }
    content = [image, {"type": "text", "text": f"{PROMPT}\n\nPage text:\n{text[:TEXT_LIMIT]}"}]
    return {
        "model": MODEL,
        "messages": [{"role": "user", "content": content}],
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
    }


def parse_answer(answer: str) -> Verdict:
    try:
        data = json.loads(answer)
    except json.JSONDecodeError:
        return Verdict("unknown", "vision answer was not JSON", 0.0)
    if not (
        isinstance(data, dict)
        and data.get("status") in STATUSES
        and isinstance(data.get("reason"), str)
    ):
        return Verdict("unknown", "vision answer had the wrong shape", 0.0)
    confidence = 0.0 if data["status"] == "unknown" else VISION_CONFIDENCE
    return Verdict(data["status"], data["reason"], confidence)


def ask(page: Page, client: anthropic.Anthropic | None) -> tuple[Verdict, int, int]:
    if client is None:
        return Verdict("unknown", "vision unavailable", 0.0), 0, 0
    response = client.messages.create(
        **build_request(page.viewport, page.text), max_tokens=MAX_OUTPUT_TOKENS
    )
    answer = next((block.text for block in response.content if block.type == "text"), "")
    usage = response.usage
    return parse_answer(answer), usage.input_tokens, usage.output_tokens


def measure(screenshot: Path, client: anthropic.Anthropic) -> tuple[int, float]:
    full_text = "word " * (TEXT_LIMIT // len("word "))
    request = build_request(screenshot.read_bytes(), full_text)
    input_tokens = client.messages.count_tokens(**request).input_tokens
    return input_tokens, cost_usd(input_tokens, ASSUMED_OUTPUT_TOKENS)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Measure the token cost of one vision check")
    parser.add_argument("--measure", type=Path, required=True, metavar="JPG")
    args = parser.parse_args(argv)
    input_tokens, cost = measure(args.measure, anthropic.Anthropic())
    print(f"input tokens: {input_tokens} (screenshot plus {TEXT_LIMIT} characters of text)")
    print(f"cost per check: ${cost:.6f} (assuming {ASSUMED_OUTPUT_TOKENS} output tokens)")


if __name__ == "__main__":
    main()
