"""Offline checks for evidence extraction, using fictional fixture text only."""

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evidence import llm, providers, rules
from evidence.annotate import EntityMatcher, amounts, dates, qualifiers, times
from evidence.documents import (
    SourceDocument, assemble_pages, federal_register_scope, html_to_text, load_document, running_headers,
)
from evidence.env import load_env
from evidence.segment import sentences

REGISTRY = [
    {"entity_id": "org_acme_holdings", "legal_name": "Acme Holdings, Inc.",
     "aliases": [{"text": "Acme", "kind": "ambiguous_short_name"}]},
    {"entity_id": "org_acme_inc", "legal_name": "Acme, Inc.",
     "aliases": [{"text": "Acme", "kind": "ambiguous_short_name"}]},
    {"entity_id": "org_northstar", "legal_name": "Northstar Pumps, Inc.",
     "aliases": [{"text": "Northstar", "kind": "short_name"}]},
]
FILING = (
    "<html><head><title>x</title></head><body>"
    "<ix:header><div>hidden XBRL facts 999</div></ix:header>"
    "<div style='display:none'>also hidden</div>"
    "<p>Item 8.01 Other Events.</p>"
    "<p>On March 3, 2026, Acme Holdings, Inc. released a firmware\nupdate that resulted in outages "
    "for certain customers.</p>"
    "<p>The outage was not caused by a cyberattack.</p>"
    "<p>The update was reverted at 6:15 UTC.</p>"
    "<p>Northstar estimates the revenue impact at approximately $12.5 million.</p>"
    "<p>Northstar is pursuing legal claims against Acme seeking damages of at least $40 million.</p>"
    "<p>The weather was pleasant.</p>"
    "</body></html>"
)


def document_from_html(html: str = FILING) -> SourceDocument:
    data = html.encode("utf-8")
    return SourceDocument(
        document_id="synthetic_filing",
        metadata={"id": "synthetic_filing", "title": "Synthetic filing", "rights_review": "approved"},
        source_sha256=hashlib.sha256(data).hexdigest(),
        text=html_to_text(data),
    )


class DocumentTests(unittest.TestCase):
    def test_html_drops_hidden_content_and_keeps_blocks(self):
        text = html_to_text(FILING.encode())
        self.assertNotIn("hidden", text)
        self.assertNotIn("999", text)
        # Source newlines inside a paragraph are whitespace, not line breaks.
        self.assertIn("released a firmware update", text)
        self.assertIn("for certain customers.\nThe outage", text)

    def test_pdf_pages_offsets_furniture_and_hyphens(self):
        pages = [
            "VerDate Sep<11>2014 10:00 Jan 01, 2026 Jkt 1 PO 1 Frm 1 Fmt 1 Sfmt 1\nThe lithium-\nion cells\nwere delayed.\n12",
            "A second page.",
        ]
        text, spans = assemble_pages(pages)
        self.assertEqual(text, "The lithium-ion cells were delayed.\n\nA second page.")
        self.assertEqual([number for _, _, number in spans], [1, 2])
        start, end, _ = spans[1]
        self.assertEqual(text[start:end], "A second page.")

    def test_running_headers_removed_at_page_edges_only(self):
        pages = [f"Acme Holdings, Inc.\nBody text {n} mentions Acme Holdings, Inc. inline.\n{n}" for n in range(10)]
        self.assertIn("Acme Holdings, Inc.", running_headers(pages))
        text, _ = assemble_pages(pages)
        self.assertEqual(text.count("Acme Holdings, Inc."), 10)  # inline mentions survive

    def test_federal_register_scope_selects_named_notice(self):
        text = ("Tail of an earlier notice. [FR Doc. 2026\N{EN DASH}00001 Filed 1\N{EN DASH}2\N{EN DASH}26; 8:45 am] "
                "BILLING CODE 1234\N{EN DASH}56\N{EN DASH}P Our notice text. [FR Doc. 2026\N{EN DASH}00002 Filed 1\N{EN DASH}2\N{EN DASH}26; 8:45 am] "
                "DATES: The next notice.")
        scope, warnings = federal_register_scope(text, "https://www.govinfo.gov/content/pkg/x/pdf/2026-00002.pdf")
        self.assertEqual(warnings, [])
        self.assertTrue(text[scope[0]:scope[1]].startswith("Our notice text."))
        self.assertNotIn("next notice", text[scope[0]:scope[1]])

    def test_recorded_hash_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "filing.html"
            path.write_text(FILING, encoding="utf-8")
            with self.assertRaises(ValueError):
                load_document(path, {"id": "x", "format": "html", "sha256": "0" * 64})
            self.assertEqual(load_document(path, {"id": "x", "format": "html"}).document_id, "x")


class AnnotationTests(unittest.TestCase):
    def test_sentences_respect_abbreviations(self):
        text = "Acme, Inc. and the U.S. Trade Representative met at 9:00 a.m. ET on Monday. A second sentence."
        spans = sentences(text)
        self.assertEqual([text[s.start:s.end] for s in spans][1], "A second sentence.")
        self.assertEqual(len(spans), 2)

    def test_timezone_label_contradicting_calendar_is_not_resolved(self):
        text = "Effective at 12:01 a.m. eastern daylight time on January 1, 2026."
        item = times(text, dates(text))[0]
        self.assertIsNone(item["timestamp"])
        self.assertIn("tz_label_contradicts_calendar", item["warnings"])
        self.assertEqual(len(item["candidates"]), 2)

    def test_consistent_labels_and_missing_dates(self):
        text = "Effective at 12:01 a.m. eastern standard time on January 1, 2026, and again on January 1, 2026."
        self.assertEqual(times(text, dates(text))[0]["timestamp"], "2026-01-01T00:01:00-05:00")
        summer = "Held at 1:00 p.m. ET on July 4, 2026."
        item = times(summer, dates(summer))[0]
        self.assertEqual(item["timestamp"], "2026-07-04T13:00:00-04:00")
        self.assertIn("offset_inferred_from_calendar", item["warnings"])
        no_year = "The update was reverted at 6:15 UTC on March 3."
        self.assertIsNone(times(no_year, dates(no_year))[0]["timestamp"])
        self.assertEqual(dates(no_year)[0]["precision"], "month_day_without_year")

    def test_amounts_and_table_captions(self):
        values = [a["value"] for a in amounts("Costs of $12.5 million, $1,200 and 25 percent.")]
        self.assertEqual(values, [12500000, 1200, 25.0])
        captioned = amounts("Expenses (in thousands): Balance $ 21,145")
        self.assertEqual(captioned[0]["warnings"], ["table_caption_in_thousands_not_applied"])

    def test_qualifiers(self):
        found = qualifiers("Northstar estimates approximately at least $5 million, which it alleges is owed.")
        self.assertTrue({"estimated", "approximate", "lower_bound", "alleged"} <= set(found))
        self.assertIn("general_risk_context", qualifiers("A failure could harm us.", "risk_factors"))

    def test_entity_matching_is_exact_and_reports_ambiguity(self):
        matcher = EntityMatcher(REGISTRY)
        found = matcher.find("Acme Holdings, Inc. sued Acme, Inc.; Acme-caused delays hit Northstar. Acmeville is unrelated.")
        by_text = [(e["text"], e["entity_id"], e["match"]) for e in found]
        self.assertEqual(by_text, [
            ("Acme Holdings, Inc.", "org_acme_holdings", "exact_legal_name"),
            ("Acme, Inc.", "org_acme_inc", "exact_legal_name"),
            ("Acme", None, "ambiguous"),
            ("Northstar", "org_northstar", "short_name"),
        ])


class RuleExtractionTests(unittest.TestCase):
    def setUp(self):
        self.document = document_from_html()
        self.result = rules.extract(self.document, EntityMatcher(REGISTRY))
        self.claims = self.result["claims"]

    def claim_with(self, fragment):
        return next(c for c in self.claims if fragment in c["quote"])

    def test_every_quote_is_an_exact_slice(self):
        self.assertGreaterEqual(len(self.claims), 5)
        for claim in self.claims:
            locator = claim["locator"]
            self.assertEqual(self.document.text[locator["start"]:locator["end"]], claim["quote"])
            self.assertEqual(claim["source"]["text_sha256"], self.document.text_sha256)
            self.assertEqual(claim["review_state"], "candidate")

    def test_categories_and_fields(self):
        event = self.claim_with("released a firmware update")
        self.assertIn("event_report", event["categories"])
        self.assertEqual(event["dates"][0]["value"], "2026-03-03")
        self.assertEqual(event["locator"]["section_kind"], "other_events")
        self.assertIn("negated", self.claim_with("not caused by")["qualifiers"])
        self.assertIn("timestamped_statement", self.claim_with("6:15 UTC")["categories"])
        legal = self.claim_with("pursuing legal claims")
        self.assertTrue({"legal_claim", "financial_figure"} <= set(legal["categories"]))
        self.assertTrue({"alleged", "lower_bound"} <= set(legal["qualifiers"]))
        self.assertEqual([a["value"] for a in legal["amounts"]], [40000000])

    def test_irrelevant_sentences_are_not_claims(self):
        self.assertFalse(any("weather" in c["quote"] for c in self.claims))

    def test_out_of_scope_text_is_excluded(self):
        document = document_from_html()
        cut = document.text.index("Northstar estimates")
        document.scope = (0, cut)
        quotes = [c["quote"] for c in rules.extract(document)["claims"]]
        self.assertFalse(any("Northstar" in q for q in quotes))

    def test_claim_ids_are_stable(self):
        again = rules.extract(document_from_html(), EntityMatcher(REGISTRY))["claims"]
        self.assertEqual([c["claim_id"] for c in again], [c["claim_id"] for c in self.claims])


class FakeMessages:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.requests = []

    def create(self, **request):
        self.requests.append(request)
        payload = self.payloads.pop(0)
        if isinstance(payload, Exception):
            raise payload
        stop_reason, body = payload
        return SimpleNamespace(
            stop_reason=stop_reason,
            content=[SimpleNamespace(type="text", text=json.dumps(body))],
            usage=SimpleNamespace(input_tokens=1000, output_tokens=200),
        )


def fake_client(*payloads):
    messages = FakeMessages(payloads)
    return SimpleNamespace(beta=SimpleNamespace(messages=messages)), messages


class LLMExtractionTests(unittest.TestCase):
    def setUp(self):
        self.document = document_from_html()
        self.rule_claims = rules.extract(self.document)["claims"]

    def run_llm(self, *payloads):
        client, messages = fake_client(*payloads)
        provider = providers.ClaudeProvider(llm.DEFAULT_MODEL, client)
        claims, run = llm.extract(self.document, self.rule_claims, provider, EntityMatcher(REGISTRY),
                                  allow_external_transmission=True)
        return claims, run, messages

    def test_transmission_requires_explicit_permission(self):
        client, messages = fake_client()
        provider = providers.ClaudeProvider(llm.DEFAULT_MODEL, client)
        with self.assertRaises(PermissionError):
            llm.extract(self.document, self.rule_claims, provider, None, allow_external_transmission=False)
        self.assertEqual(messages.requests, [])

    def test_quotes_are_verified_and_fields_recomputed(self):
        proposals = {"claims": [
            {"quote": "The outage was not caused by a cyberattack.", "categories": ["causal_attribution"],
             "qualifiers": ["negated"], "assertion": "Acme states the outage was not a cyberattack."},
            # Changed spacing still locates the source span.
            {"quote": "Northstar  estimates the revenue impact at approximately $12.5 million.",
             "categories": ["financial_figure"], "qualifiers": ["estimated"], "assertion": "Northstar estimate."},
            {"quote": "Acme admitted liability for all losses.", "categories": ["legal_claim"],
             "qualifiers": [], "assertion": "Fabricated."},
        ]}
        claims, run, messages = self.run_llm(("end_turn", proposals))
        self.assertEqual(len(claims), 2)
        self.assertEqual(run.report()["rejected_proposals"], 1)
        self.assertEqual(run.rejected[0]["reason"], "quote_not_in_excerpt")
        for claim in claims:
            self.assertEqual(self.document.text[claim["locator"]["start"]:claim["locator"]["end"]], claim["quote"])
        figure = next(c for c in claims if "revenue impact" in c["quote"])
        self.assertEqual(figure["quote_match"], "whitespace_or_quote_mark_normalized")
        self.assertEqual([a["value"] for a in figure["amounts"]], [12500000])
        request = messages.requests[0]
        self.assertEqual(request["model"], llm.DEFAULT_MODEL)
        self.assertEqual(request["output_config"]["format"]["type"], "json_schema")
        self.assertIn("<excerpt>", request["messages"][0]["content"])

    def test_merge_records_agreement(self):
        quote = "The outage was not caused by a cyberattack."
        claims, _, _ = self.run_llm(("end_turn", {"claims": [
            {"quote": quote, "categories": ["event_report"], "qualifiers": [], "assertion": "x"}]}))
        merged = llm.merge(self.rule_claims, claims)
        self.assertEqual(len(merged), len(self.rule_claims))
        target = next(c for c in merged if c["quote"] == quote)
        self.assertEqual(target["extractors"], ["llm:" + llm.DEFAULT_MODEL, "rules-v1"])
        self.assertIn("event_report", target["categories"])

    def test_refusals_and_bad_json_are_recorded_not_used(self):
        claims, run, _ = self.run_llm(("refusal", {"claims": []}))
        self.assertEqual(claims, [])
        self.assertIn("stop_reason=refusal", run.errors[0])
        claims, run, _ = self.run_llm(("end_turn", {"unexpected": True}))
        self.assertEqual(claims, [])
        self.assertIn("expected JSON", run.errors[0])

    def test_locate_rejects_ambiguous_and_short_quotes(self):
        text = "Repeated sentence here. Repeated sentence here."
        self.assertEqual(llm.locate(text, "Repeated sentence here.", 0, len(text)), "quote_not_unique")
        self.assertEqual(llm.locate(text, "Repeated", 0, len(text)), "quote_too_short")

    def test_locate_tolerates_straightened_quote_marks(self):
        text = "Northstar\N{RIGHT SINGLE QUOTATION MARK}s plant was \N{LEFT DOUBLE QUOTATION MARK}idle\N{RIGHT DOUBLE QUOTATION MARK} for a week."
        found = llm.locate(text, "Northstar's plant was \"idle\" for a week.", 0, len(text))
        self.assertEqual(found, (0, len(text), "whitespace_or_quote_mark_normalized"))


PROPOSAL = {"claims": [{"quote": "The outage was not caused by a cyberattack.", "categories": ["causal_attribution"],
                        "qualifiers": ["negated"], "assertion": "Acme states the outage was not a cyberattack."}]}


class FakeOpenAI:
    """Mimics ``client.responses.create`` of the OpenAI Responses API."""

    def __init__(self, *payloads):
        self.payloads = list(payloads)
        self.requests = []
        self.responses = self

    def create(self, **request):
        self.requests.append(request)
        status, body, refused = self.payloads.pop(0)
        part = SimpleNamespace(type="refusal", refusal="no") if refused else SimpleNamespace(type="output_text")
        return SimpleNamespace(
            status=status,
            incomplete_details=SimpleNamespace(reason="max_output_tokens") if status == "incomplete" else None,
            output=[SimpleNamespace(type="reasoning"), SimpleNamespace(type="message", content=[part])],
            output_text="" if refused else json.dumps(body),
            usage=SimpleNamespace(input_tokens=900, output_tokens=300),
        )


class FakeGemini:
    """Mimics ``client.models.generate_content`` of the Google Gen AI SDK."""

    def __init__(self, *payloads):
        self.payloads = list(payloads)
        self.requests = []
        self.models = self

    def generate_content(self, **request):
        self.requests.append(request)
        finish_reason, body = self.payloads.pop(0)
        parts = [SimpleNamespace(text="thinking...", thought=True), SimpleNamespace(text=json.dumps(body), thought=None)]
        return SimpleNamespace(
            candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name=finish_reason),
                                        content=SimpleNamespace(parts=parts))],
            prompt_feedback=None,
            usage_metadata=SimpleNamespace(prompt_token_count=800, candidates_token_count=100, thoughts_token_count=50),
        )


class FailingProvider:
    name, model = "openai", "test-model"

    def __init__(self, fatal):
        self.fatal = fatal

    def complete(self, *args):
        raise providers.ProviderError("HTTP 401: bad key" if self.fatal else "HTTP 503: overloaded", fatal=self.fatal)


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.document = document_from_html()
        self.rule_claims = rules.extract(self.document)["claims"]

    def extract(self, provider, **options):
        return llm.extract(self.document, self.rule_claims, provider, EntityMatcher(REGISTRY),
                           allow_external_transmission=True, **options)

    def test_openai_structured_output_is_verified_like_claude(self):
        client = FakeOpenAI(("completed", PROPOSAL, False))
        claims, run = self.extract(providers.create("openai", "gpt-5", client))
        self.assertEqual([c["extractors"] for c in claims], [["llm:gpt-5"]])
        self.assertEqual(run.report()["provider"], "openai")
        self.assertEqual((run.input_tokens, run.output_tokens), (900, 300))
        request = client.requests[0]
        self.assertEqual(request["text"]["format"]["type"], "json_schema")
        self.assertTrue(request["text"]["format"]["strict"])
        self.assertFalse(request["store"])
        self.assertIn("<excerpt>", request["input"])

    def test_openai_refusal_and_truncation_are_recorded(self):
        claims, run = self.extract(providers.create("openai", "gpt-5", FakeOpenAI(("completed", {}, True))))
        self.assertEqual(claims, [])
        self.assertIn("refusal", run.errors[0])
        claims, run = self.extract(providers.create("openai", "gpt-5", FakeOpenAI(("incomplete", PROPOSAL, False))))
        self.assertEqual(claims, [])
        self.assertIn("max_tokens", run.errors[0])

    def test_openai_effort_is_capped_at_high(self):
        client = FakeOpenAI(("completed", PROPOSAL, False))
        self.extract(providers.create("openai", "gpt-5", client), effort="max")
        self.assertEqual(client.requests[0]["reasoning"], {"effort": "high"})

    def test_gemini_json_output_skips_thought_parts(self):
        client = FakeGemini(("STOP", PROPOSAL))
        claims, run = self.extract(providers.create("gemini", "gemini-2.5-pro", client))
        self.assertEqual(len(claims), 1)
        self.assertEqual(run.output_tokens, 150)
        config = client.requests[0]["config"]
        self.assertEqual(config["response_mime_type"], "application/json")
        self.assertEqual(config["response_json_schema"], llm.SCHEMA)

    def test_gemini_safety_block_is_recorded(self):
        claims, run = self.extract(providers.create("gemini", "gemini-2.5-pro", FakeGemini(("SAFETY", PROPOSAL))))
        self.assertEqual(claims, [])
        self.assertIn("finish_reason=SAFETY", run.errors[0])

    def test_fatal_errors_stop_and_transient_errors_skip(self):
        with self.assertRaises(RuntimeError):
            self.extract(FailingProvider(fatal=True))
        claims, run = self.extract(FailingProvider(fatal=False))
        self.assertEqual(claims, [])
        self.assertIn("HTTP 503", run.errors[0])

    def test_model_and_key_resolution(self):
        saved = {k: os.environ.pop(k, None) for k in ("OPENAI_MODEL", "OPENAI_API_KEY")}
        try:
            self.assertEqual(providers.resolve_model("openai"), providers.DEFAULT_MODELS["openai"])
            os.environ["OPENAI_MODEL"] = "from-env"
            self.assertEqual(providers.resolve_model("openai"), "from-env")
            self.assertEqual(providers.resolve_model("openai", "from-flag"), "from-flag")
            with self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
                providers.api_key("openai")
            with self.assertRaises(ValueError):
                providers.create("mistral")
        finally:
            for key, value in saved.items():
                os.environ.pop(key, None)
                if value is not None:
                    os.environ[key] = value


class EnvFileTests(unittest.TestCase):
    def test_env_file_sets_missing_variables_only(self):
        names = ["CFI_TEST_A", "CFI_TEST_B", "CFI_TEST_C", "CFI_TEST_D"]
        os.environ["CFI_TEST_D"] = "kept"
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / ".env"
                path.write_text(
                    "# comment\n"
                    "CFI_TEST_A=plain\n"
                    "export CFI_TEST_B=\"quoted # not a comment\"\n"
                    "CFI_TEST_C=value # comment\n"
                    "CFI_TEST_D=overridden\n",
                    encoding="utf-8",
                )
                self.assertEqual(load_env(path), ["CFI_TEST_A", "CFI_TEST_B", "CFI_TEST_C"])
                self.assertEqual(load_env(Path(folder) / "missing"), [])
            self.assertEqual([os.environ[n] for n in names], ["plain", "quoted # not a comment", "value", "kept"])
        finally:
            for name in names:
                os.environ.pop(name, None)


if __name__ == "__main__":
    unittest.main()
