"""Claude calls through the Anthropic SDK."""

import sys
from collections.abc import Generator

import anthropic

from data_agent import config

MODEL = config.get("DATA_AGENT_MODEL", "claude-opus-5-5")

client = anthropic.Anthropic(api_key=config.get("ANTHROPIC_API_KEY"))


def stream(
    messages: list[dict],
    system: str,
    tools: list[dict],
    tool_choice: dict | None = None,
    max_tokens: int = 16000,
) -> Generator[dict, None, anthropic.types.Message]:
    """Send the conversation and stream Claude's reply as it is written.

    Yields {"type": "text_delta", "text": "..."} per text piece and returns the
    complete message: `message = yield from llm.stream(...)`.

    Closing the generator (GeneratorExit) closes the HTTP stream.

    `tool_choice`: {"type": "none"} forces a text answer; tools are still sent
    since the history contains tool calls.

    Top-level `cache_control` caches the whole prefix. The cache matches an
    identical prefix only: history must be append-only.
    """
    options = {"tool_choice": tool_choice} if tool_choice else {}
    with client.messages.stream(
        model=MODEL,
        max_tokens=max_tokens,
        system=system,
        messages=messages,
        tools=tools,
        cache_control={"type": "ephemeral"},
        **options,
    ) as reply:
        for text in reply.text_stream:
            yield {"type": "text_delta", "text": text}
        message = reply.get_final_message()
    log_usage(message.usage)
    return message


def log_usage(usage) -> None:
    """Log one line of token usage per request (new, cached, written)."""
    print(
        f"tokens: {usage.input_tokens} new, {usage.cache_read_input_tokens or 0} cached, "
        f"{usage.cache_creation_input_tokens or 0} written to cache, {usage.output_tokens} out",
        file=sys.stderr,
        flush=True,
    )
