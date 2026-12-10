import json
import unittest
from unittest import mock

import requests

from kb import query_parser
from kb.query_parser import GroqQueryParser, QueryParserError, parse_query_offline, query_from_llm_json
from kb.retrieval import CHARACTER_ALIASES, ITEM_ALIASES, NameResolver

CHARACTERS = NameResolver(
    ["Arlecchino", "Furina", "Hu Tao", "Kaeya", "Nahida", "Neuvillette", "Raiden Shogun", "Yae Miko"],
    CHARACTER_ALIASES,
)
ITEMS = NameResolver(
    [
        "Deepwood Memories", "Gilded Dreams", "Instructor", "Sacrificial Jade",
        "Primordial Jade Winged-Spear", "Staff of the Scarlet Sands", "Engulfing Lightning",
    ],
    ITEM_ALIASES,
    min_word_length=None,
)


def parse(text):
    return parse_query_offline(text, CHARACTERS, ITEMS)


class OfflineParserTests(unittest.TestCase):
    def test_teammate_deepwood_is_a_condition_not_an_item(self):
        query = parse("nahida pakai artifact apa kalau teman sudah pakai deepwood")
        self.assertEqual(query.character, "nahida")
        self.assertEqual(query.topic, "artifact")
        self.assertEqual(query.conditions, {"deepwood_covered"})
        self.assertEqual(query.mentioned_items, [])
        self.assertEqual(query.parser, "offline")

    def test_deepwood_for_the_character_itself_is_an_item(self):
        query = parse("raiden bisa pakai deepwood di tim hyperbloom?")
        self.assertNotIn("deepwood_covered", query.conditions)
        self.assertEqual(query.mentioned_items, ["Deepwood Memories"])
        self.assertEqual(query.team, "hyperbloom")
        self.assertEqual(query.intent, "check_item_eligibility")

    def test_deepwood_held_by_teammate_passive_form(self):
        self.assertIn("deepwood_covered", parse("yae artifact apa, deepwood sudah dipakai teman").conditions)

    def test_role_team_and_topic(self):
        query = parse("raiden reaction dps lunar senjata apa?")
        self.assertEqual(
            (query.character, query.role, query.team, query.topic),
            ("raiden", "damage_support", "lunar", "weapon"),
        )
        self.assertEqual(query.active_conditions(), {"lunar"})

    def test_roles(self):
        cases = {
            "build furina support": "support",
            "nahida supp artifact apa": "support",
            "arlecchino main dps": "on_field_dps",
            "mavuika on-field": "on_field_dps",
            "furina sub dps": "damage_support",
            "mavuika damage support": "damage_support",
            "nahida healer": "pure_support",
            "build pure support nahida": "pure_support",
            "build raiden": None,
            "raiden main dps vs support": None,  # several roles: none is chosen
        }
        for text, role in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse(text).role, role)

    def test_several_topics_means_whole_build(self):
        self.assertIsNone(parse("raiden senjata dan artifact apa").topic)

    def test_character_typo_is_kept_for_v3(self):
        self.assertEqual(parse("arlechino tim vape senjata apa").character, "arlechino")

    def test_unknown_name_after_build_is_kept(self):
        self.assertEqual(parse("build naruto dong").character, "naruto")

    def test_no_character(self):
        self.assertIsNone(parse("artifact apa yang bagus?").character)
        self.assertIsNone(parse("karakter baru yang bagus apa").character)

    def test_common_words_are_not_items(self):
        query = parse("neuvillette main stat sands apa")
        self.assertEqual(query.topic, "main_stats")
        self.assertEqual(query.mentioned_items, [])
        self.assertEqual(parse("raiden pakai jade spear?").mentioned_items, [])

    def test_conditions(self):
        self.assertEqual(parse("yae senjata f2p untuk pemula").conditions, {"f2p", "early_game"})
        self.assertIn("sole_electro", parse("raiden satu-satunya electro di tim").conditions)
        self.assertIn("sacrificial_jade", parse("mualani pakai sacrificial jade").conditions)

    def test_intents(self):
        self.assertEqual(parse("hitung damage raiden pakai engulfing").intent, "out_of_scope")
        self.assertEqual(parse("raiden boleh pakai gilded dreams?").intent, "check_item_eligibility")
        self.assertEqual(parse("raiden main dps vs reaction dps").intent, "compare_profiles")
        self.assertEqual(parse("build raiden").intent, "build_recommendation")


class LlmJsonTests(unittest.TestCase):
    def test_values_outside_vocabulary_are_dropped(self):
        query = query_from_llm_json(
            "q",
            {
                "character": " Raiden Shogun ",
                "role": "Damage_Support",
                "team": "freeze",
                "topic": "everything",
                "conditions": ["lunar", "made_up", 3],
                "mentioned_items": ["gilded", "Unknown Sword"],
                "intent": "chat",
            },
            ITEMS,
        )
        self.assertEqual(query.character, "Raiden Shogun")
        self.assertEqual(query.role, "damage_support")
        self.assertIsNone(query_from_llm_json("q", {"role": "main_dps"}).role)  # old vocabulary
        self.assertIsNone(query.team)
        self.assertIsNone(query.topic)
        self.assertEqual(query.conditions, {"lunar"})
        self.assertEqual(query.mentioned_items, ["Gilded Dreams"])
        self.assertEqual(query.intent, "build_recommendation")
        self.assertEqual(query.parser, "groq")

    def test_empty_character_becomes_none(self):
        self.assertIsNone(query_from_llm_json("q", {"character": "  "}).character)


class _Response:
    def __init__(self, status_code=200, content="", text=""):
        self.status_code = status_code
        self._content = content
        self.text = text

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


class GroqParserTests(unittest.TestCase):
    def parser(self, **kwargs):
        return GroqQueryParser(CHARACTERS, ITEMS, api_key=kwargs.pop("api_key", "test-key"), **kwargs)

    def test_parses_json_answer(self):
        answer = json.dumps({"character": "Nahida", "conditions": ["deepwood_covered"], "topic": "artifact"})
        with mock.patch.object(query_parser.requests, "post", return_value=_Response(content=answer)) as post:
            query = self.parser().parse("nahida kalau teman pakai deepwood")
        self.assertEqual((query.character, query.topic, query.parser), ("Nahida", "artifact", "groq"))
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["model"], "openai/gpt-oss-120b")
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(body["reasoning_effort"], "low")

    def test_dropped_character_is_taken_from_keyword_parser(self):
        answer = json.dumps({"character": None, "role": "pure_support"})
        with mock.patch.object(query_parser.requests, "post", return_value=_Response(content=answer)):
            query = self.parser().parse("nahida healer bisa ga?")
        self.assertEqual((query.character, query.role, query.parser), ("nahida", "pure_support", "groq"))
        self.assertIn("parser kata kunci", query.parser_note)

    def test_unknown_character_after_build_is_kept_for_v3(self):
        with mock.patch.object(query_parser.requests, "post", return_value=_Response(content="{}")):
            self.assertEqual(self.parser().parse("build naruto dong").character, "naruto")

    def test_out_of_scope_keyword_wins(self):
        answer = json.dumps({"character": "Raiden Shogun", "intent": "build_recommendation"})
        with mock.patch.object(query_parser.requests, "post", return_value=_Response(content=answer)):
            query = self.parser().parse("hitung damage raiden pakai engulfing")
        self.assertEqual(query.intent, "out_of_scope")
        self.assertIn("out_of_scope", query.parser_note)

    def test_answer_without_corrections_has_no_note(self):
        answer = json.dumps({"character": "Furina", "role": "support"})
        with mock.patch.object(query_parser.requests, "post", return_value=_Response(content=answer)):
            query = self.parser().parse("furina support build")
        self.assertEqual((query.role, query.parser_note), ("support", None))

    def test_json_in_code_fence(self):
        answer = '```json\n{"character": "Yae Miko"}\n```'
        with mock.patch.object(query_parser.requests, "post", return_value=_Response(content=answer)):
            self.assertEqual(self.parser().parse("yae").character, "Yae Miko")

    def test_falls_back_to_offline_parser(self):
        failures = [
            _Response(status_code=429, text="rate limited"),
            _Response(content="not json"),
            _Response(content="[1, 2]"),
            requests.ConnectionError("down"),
        ]
        for failure in failures:
            with self.subTest(failure=failure):
                kwargs = {"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure}
                with mock.patch.object(query_parser.requests, "post", **kwargs):
                    query = self.parser().parse("build raiden lunar")
                self.assertEqual(query.parser, "offline_fallback")
                self.assertEqual(query.character, "raiden")
                self.assertTrue(query.parser_note)

    def test_missing_key_falls_back_without_request(self):
        parser = self.parser()
        parser.api_key = None
        with mock.patch.object(query_parser.requests, "post") as post:
            query = parser.parse("build raiden")
        post.assert_not_called()
        self.assertEqual(query.parser, "offline_fallback")
        self.assertIn("GROQ_API_KEY", query.parser_note)

    def test_fallback_can_be_disabled(self):
        with mock.patch.object(query_parser.requests, "post", return_value=_Response(status_code=500)):
            with self.assertRaises(QueryParserError):
                self.parser(fallback=False).parse("build raiden")


if __name__ == "__main__":
    unittest.main()
