"""Real-call smoke test: one OpenRouter chat reply and one Ollama embedding."""

import sys

from incidentpilot.llm import LLMClient, LLMError, LLMSettings


def main() -> int:
    settings = LLMSettings()
    client = LLMClient(settings)
    try:
        chat = client.chat("Reply with the single word: pong")
        print(f"chat  model={chat.model} latency={chat.latency_seconds:.2f}s reply={chat.text!r}")
        emb = client.embed("Checkout latency spiked after the deploy.")
        print(f"embed model={emb.model} latency={emb.latency_seconds:.2f}s dims={len(emb.vector)}")
    except LLMError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
