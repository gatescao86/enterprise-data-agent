"""Chat with the agent in the terminal.

Run:  uv run python -m data_agent.cli

The agent yields events; this file only decides how to print them.
"""

import json

from data_agent import agent, conversations, llm

PREVIEW_CHARS = 300  # keep the terminal readable; Claude still gets everything


def main() -> None:
    conversation = conversations.new()
    print(f"Chatting with {llm.MODEL}. Type 'exit' to quit.")
    print(f"Workspace: {conversation.workspace}\n")

    while True:
        question = input("you> ").strip()
        if question == "exit":
            break
        if not question:
            continue
        mid_text = False  # True while Claude's streamed text is being printed
        for event in agent.run_turn(conversation, question):
            if event["type"] == "text_delta":
                if not mid_text:
                    print("claude> ", end="")
                print(event["text"], end="", flush=True)
                mid_text = True
                continue
            if mid_text:
                print("\n")
                mid_text = False
                if event["type"] == "answer":
                    continue  # already printed, piece by piece
            print_event(event)


def print_event(event: dict) -> None:
    match event["type"]:
        case "tool_start":
            tool_input = dict(event["input"])
            if event["name"] == "plan_steps":
                print("  [plan]")
                for number, step in enumerate(tool_input.get("steps", []), 1):
                    print(f"    {number}. {step}")
                return
            step = tool_input.pop("step", None)
            tool_input.pop("status", None)  # older chats
            prefix = f"[step {step}] " if step else ""
            print(f"  {prefix}[tool] {event['name']}({json.dumps(tool_input)})")
        case "tool_end":
            output = event["output"]
            if len(output) > PREVIEW_CHARS:
                output = output[:PREVIEW_CHARS] + f"... [{len(event['output'])} characters]"
            print(f"  [result] {output}")
            for path in event["artifacts"]:
                print(f"  [artifact] {path}")
        case "answer":
            print(f"claude> {event['text']}\n")
        case "error":
            print(f"[error] {event['message']}\n")


if __name__ == "__main__":
    main()
