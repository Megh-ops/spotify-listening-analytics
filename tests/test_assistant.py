import unittest
from unittest.mock import call, patch

from frontend.assistant import (
    execute_analytics_tool,
    fast_top_artists_year_answer,
    fast_top_tracks_answer,
    run_chat_turn,
)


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
    def test_fast_top_artists_in_a_year_uses_inclusive_year_dates(self):
        with patch(
            "frontend.assistant.get_analytics_json",
            return_value=[
                {
                    "artist_name": "Example artist",
                    "listening_hours": 12.5,
                    "play_events": 80,
                }
            ],
        ) as get_json:
            answer = fast_top_artists_year_answer(
                "top artists in 2020",
                "http://127.0.0.1:8000",
            )

        self.assertIn("Top 1 artists in 2020 by listening hours", answer)
        self.assertIn("Example artist — 12.50 hours · 80 plays", answer)
        get_json.assert_called_once_with(
            "/api/v1/analytics/top-artists",
            {
                "start_date": "2020-01-01",
                "end_date": "2020-12-31",
                "limit": 10,
            },
            "http://127.0.0.1:8000",
        )

    def test_fast_top_tracks_question_uses_api_without_model(self):
        with patch(
            "frontend.assistant.get_analytics_json",
            side_effect=[
                [
                    {
                        "track_name": "Example song",
                        "artist_name": "Example artist",
                        "play_events": 7,
                        "listening_hours": 1.25,
                    }
                ],
                [
                    {
                        "track_name": "Long song",
                        "artist_name": "Example artist",
                        "play_events": 3,
                        "listening_hours": 5.5,
                    }
                ],
            ],
        ) as get_json:
            result = fast_top_tracks_answer(
                "What are my top 20 songs?",
                "http://127.0.0.1:8000",
            )

        answer, has_more = result
        self.assertFalse(has_more)
        self.assertIn("Top 1 songs by play events", answer)
        self.assertIn("Example song — Example artist · 7 plays · 1.25 hours", answer)
        self.assertIn("Top 1 songs by listening hours", answer)
        self.assertIn("Long song — Example artist · 3 plays · 5.50 hours", answer)
        self.assertEqual(
            get_json.call_args_list,
            [
                call(
                    "/api/v1/analytics/top-tracks",
                    {"limit": 20},
                    "http://127.0.0.1:8000",
                ),
                call(
                    "/api/v1/analytics/top-tracks",
                    {"limit": 20, "sort_by": "listening_hours"},
                    "http://127.0.0.1:8000",
                ),
            ],
        )

    def test_unnumbered_top_tracks_are_paginated_in_twenty_song_pages(self):
        songs = [
            {
                "track_name": f"Song {rank}",
                "artist_name": "Example artist",
                "play_events": rank,
                "listening_hours": float(rank),
            }
            for rank in range(1, 22)
        ]
        with patch(
            "frontend.assistant.get_analytics_json",
            side_effect=[songs, songs],
        ) as get_json:
            result = fast_top_tracks_answer(
                "display top songs",
                "http://127.0.0.1:8000",
            )

        answer, has_more = result
        self.assertTrue(has_more)
        self.assertIn("20. Song 20", answer)
        self.assertNotIn("21. Song 21", answer)
        self.assertEqual(get_json.call_args_list[0].args[1], {"limit": 21})

        final_song = [songs[-1]]
        with patch(
            "frontend.assistant.get_analytics_json",
            side_effect=[final_song, final_song],
        ) as get_json:
            result = fast_top_tracks_answer(
                "display top songs",
                "http://127.0.0.1:8000",
                offset=20,
            )

        answer, has_more = result
        self.assertFalse(has_more)
        self.assertIn("Songs ranked 21–21 by play events", answer)
        self.assertIn("21. Song 21", answer)
        self.assertEqual(
            get_json.call_args_list[0].args[1],
            {"limit": 21, "offset": 20},
        )

    def test_fast_top_tracks_leaves_complex_requests_for_the_model(self):
        with patch("frontend.assistant.get_analytics_json") as get_json:
            answer = fast_top_tracks_answer(
                "What are my top 20 songs in 2025 by listening hours?",
                "http://127.0.0.1:8000",
            )

        self.assertIsNone(answer)
        get_json.assert_not_called()

    def test_fast_top_tracks_rejects_limits_above_api_maximum(self):
        with patch("frontend.assistant.get_analytics_json") as get_json:
            answer, has_more = fast_top_tracks_answer(
                "What are my top 101 songs?",
                "http://127.0.0.1:8000",
            )

        self.assertIn("between 1 and 100", answer)
        self.assertFalse(has_more)
        get_json.assert_not_called()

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

    def test_top_tracks_tool_dispatches_to_aggregate_endpoint(self):
        with patch(
            "frontend.assistant.get_analytics_json",
            return_value=[{"track_name": "Example song", "play_events": 5}],
        ) as get_json:
            result = execute_analytics_tool(
                "get_top_tracks",
                {"limit": 5, "start_date": "2025-01-01"},
                "http://127.0.0.1:8000",
            )

        self.assertEqual(
            result,
            {
                "by_play_events": [{"track_name": "Example song", "play_events": 5}],
                "by_listening_hours": [
                    {"track_name": "Example song", "play_events": 5}
                ],
            },
        )
        self.assertEqual(
            get_json.call_args_list,
            [
                call(
                    "/api/v1/analytics/top-tracks",
                    {"start_date": "2025-01-01", "limit": 5},
                    "http://127.0.0.1:8000",
                ),
                call(
                    "/api/v1/analytics/top-tracks",
                    {
                        "start_date": "2025-01-01",
                        "limit": 5,
                        "sort_by": "listening_hours",
                    },
                    "http://127.0.0.1:8000",
                ),
            ],
        )
        with self.assertRaises(ValueError):
            execute_analytics_tool(
                "get_top_tracks",
                {"limit": 0},
                "http://127.0.0.1:8000",
            )

    def test_chat_answers_top_tracks_using_aggregate_tool_result(self):
        client = FakeClient(
            FakeResponse(
                "tool_use",
                {
                    "type": "tool_use",
                    "id": "tool-tracks",
                    "name": "get_top_tracks",
                    "input": {"limit": 5},
                },
            ),
            FakeResponse(
                "end_turn",
                {"type": "text", "text": "Here are your five most-played songs."},
            ),
        )
        with patch(
            "frontend.assistant.get_analytics_json",
            return_value=[{"track_name": "Example song", "play_events": 5}],
        ) as get_json:
            _, answer = run_chat_turn(
                [],
                "What are my top five songs?",
                "ollama",
                "test-model",
                "http://127.0.0.1:8000",
                client=client,
            )

        self.assertEqual(answer, "Here are your five most-played songs.")
        self.assertIn(
            "get_top_tracks",
            {tool["name"] for tool in client.messages.calls[0]["tools"]},
        )
        self.assertEqual(get_json.call_count, 2)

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
