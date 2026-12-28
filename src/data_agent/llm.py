"""Talk to Claude through the official Anthropic SDK."""

import sys
from collections.abc import Generator

import anthropic

from data_agent import config

MODEL = config.get("DATA_AGENT_MODEL", "claude-opus-5-5")

client = anthropic.Anthropic(api_key=config.get("ANTHROPIC_API_KEY"))


def stream(
    messages: list[dict], system: str, tools: list[dict], tool_choice: dict | None = None
) -> Generator[dict, None, anthropic.types.Message]:
    """Send the conversation and stream Claude's reply as it is written.

    Yields {"type": "text_delta", "text": "..."} for each piece of text, then
    RETURNS the complete message (with any tool_use blocks). A generator's
    return value is what `yield from` gives back, so the caller writes:

        message = yield from llm.stream(...)

    which passes every text_delta on to its own caller, then gets the message.

    If the caller stops listening (the browser disconnected), Python raises
    GeneratorExit at the current `yield`; leaving the `with` block then closes
    the HTTP connection, so Claude stops writing and we stop paying for it.

    `tool_choice`: {"type": "none"} makes Claude answer in text without calling
    a tool. The tools are still sent, because the history contains tool calls.

    Prompt caching: every step of the agent loop re-sends the tools, the system
    prompt and the whole history (attached PDFs included). `cache_control` asks
    the API to cache all of it up to the last block, so the next step reads that
    part from the cache at a small fraction of the price instead of paying for
    it again. The cache only matches an identical prefix, so the history must
    only ever grow at the end: never edit earlier messages.
    """
    options = {"tool_choice": tool_choice} if tool_choice else {}
    with client.messages.stream(
        model=MODEL,
        max_tokens=16000,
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
    """One line per request in the server log, to see what caching saves:
    `cached` tokens cost a tenth or less of `new` ones; `written` a bit more."""
    print(
        f"tokens: {usage.input_tokens} new, {usage.cache_read_input_tokens or 0} cached, "
        f"{usage.cache_creation_input_tokens or 0} written to cache, {usage.output_tokens} out",
        file=sys.stderr,
        flush=True,
    )
