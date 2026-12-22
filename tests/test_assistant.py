import unittest
from unittest.mock import patch

from frontend.assistant import execute_analytics_tool, run_chat_turn


class FakeBlock:
    def __init__(self, value):
        self.value = value

    def model_dump(self, exclude_none=True):
        return self.value


class FakeResponse:
    def __init__(self, stop_reason, *blocks):
        self.stop_reason = stop_reason
        self.content = [FakeBlock(block) for block in blocks]


class FakeMessages:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


class FakeClient:
    def __init__(self, *responses):
        self.messages = FakeMessages(*responses)


class AssistantTests(unittest.TestCase):
    def test_tool_dispatch_uses_only_allow_list_and_validates_limit(self):
        with patch(
            "frontend.assistant.get_analytics_json",
            return_value=[{"artist_name": "Example"}],
        ) as get_json:
            result = execute_analytics_tool(
                "get_top_artists",
                {"limit": 5, "start_date": "2025-01-01"},
                "http://127.0.0.1:8000",
            )

        self.assertEqual(result, [{"artist_name": "Example"}])
        get_json.assert_called_once_with(
            "/api/v1/analytics/top-artists",
            {"start_date": "2025-01-01", "limit": 5},
            "http://127.0.0.1:8000",
        )
        with self.assertRaises(ValueError):
            execute_analytics_tool("run_sql", {}, "http://127.0.0.1:8000")
        with self.assertRaises(ValueError):
            execute_analytics_tool(
                "get_top_artists",
                {"limit": 1000},
                "http://127.0.0.1:8000",
            )

    def test_chat_answers_using_aggregate_tool_result(self):
        client = FakeClient(
            FakeResponse(
                "tool_use",
                {
                    "type": "tool_use",
                    "id": "tool-1",
                    "name": "get_top_artists",
                    "input": {"limit": 1},
                },
            ),
            FakeResponse(
                "end_turn",
                {"type": "text", "text": "Your top artist is Example."},
            ),
        )
        with patch(
            "frontend.assistant.get_analytics_json",
            return_value=[{"artist_name": "Example", "listening_hours": 12.5}],
        ):
            messages, answer = run_chat_turn(
                [],
                "Who is my top artist?",
                "ollama",
                "test-model",
                "http://127.0.0.1:8000",
                client=client,
            )

        self.assertEqual(answer, "Your top artist is Example.")
        self.assertEqual(len(client.messages.calls), 2)
        self.assertEqual(
            client.messages.calls[0]["thinking"],
            {"type": "disabled"},
        )
        self.assertEqual(client.messages.calls[0]["max_tokens"], 768)
        self.assertIn("Example", str(messages))
        self.assertNotIn("ip_addr", str(messages))

    def test_chat_provider_configuration_is_explicit(self):
        with self.assertRaisesRegex(ValueError, "ANTHROPIC_API_KEY"):
            run_chat_turn(
                [],
                "Question",
                "anthropic",
                "test-model",
                "http://127.0.0.1:8000",
            )
        with self.assertRaisesRegex(ValueError, "AI_PROVIDER"):
            run_chat_turn(
                [],
                "Question",
                "unknown",
                "test-model",
                "http://127.0.0.1:8000",
            )

    def test_ollama_uses_local_anthropic_compatible_endpoint(self):
        client = FakeClient(FakeResponse("end_turn", {"type": "text", "text": "Hello."}))
        with patch("frontend.assistant.Anthropic", return_value=client) as factory:
            _, answer = run_chat_turn(
                [],
                "Hello",
                "ollama",
                "qwen3:4b",
                "http://127.0.0.1:8000",
                ollama_base_url="http://127.0.0.1:11434",
            )

        self.assertEqual(answer, "Hello.")
        factory.assert_called_once_with(
            api_key="ollama",
            base_url="http://127.0.0.1:11434",
            timeout=180.0,
            max_retries=0,
        )
        self.assertEqual(
            client.messages.calls[0]["thinking"],
            {"type": "disabled"},
        )


if __name__ == "__main__":
    unittest.main()
