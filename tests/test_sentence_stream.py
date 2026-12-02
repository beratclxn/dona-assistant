"""Unit tests for <think> stripping, [MOOD:xxx] extraction, and sentence streaming."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dona.brain.llm import parse_mood_and_stream_sentences


class TestSentenceStreaming(unittest.TestCase):
    def test_strips_think_block_and_extracts_split_mood(self) -> None:
        tokens = [
            "<thi",
            "nk>let me decide",
            " what to say</th",
            "ink>[MO",
            "OD:anxious] ",
            "Honey, the room ",
            "is 28.5 degrees! ",
            "Open a window ",
            "right now.",
        ]
        moods: list[str] = []
        sentences = list(parse_mood_and_stream_sentences(tokens, on_mood=moods.append))

        self.assertEqual(moods, ["anxious"])
        self.assertEqual(
            sentences,
            [
                "Honey, the room is 28.5 degrees!",
                "Open a window right now.",
            ],
        )

    def test_handles_abbreviations_ellipses_and_no_mood_tag(self) -> None:
        tokens = [
            "Oh dear... ",
            "Dr. Smith said you need water, ",
            "and don't forget your umbrella!",
        ]
        moods: list[str] = []
        sentences = list(parse_mood_and_stream_sentences(tokens, on_mood=moods.append))

        self.assertEqual(moods, [])
        self.assertEqual(
            sentences,
            [
                "Oh dear...",
                "Dr. Smith said you need water, and don't forget your umbrella!",
            ],
        )

    def test_strips_mid_sentence_mood_and_stage_directions(self) -> None:
        tokens = [
            "Mood: worried. ",
            "*sighs* Honey, ",
            "[MOOD: ",
            "worried] (anxious) ",
            "drink some water [calm] right now!",
        ]
        moods: list[str] = []
        sentences = list(parse_mood_and_stream_sentences(tokens, on_mood=moods.append))

        self.assertIn("worried", moods)
        joined = " ".join(sentences)
        self.assertNotIn("MOOD", joined.upper())
        self.assertNotIn("sighs", joined.lower())
        self.assertNotIn("anxious", joined.lower())
        self.assertNotIn("[calm]", joined.lower())
        self.assertIn("Honey, drink some water right now!", joined)


if __name__ == "__main__":
    unittest.main()
