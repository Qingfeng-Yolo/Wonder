import http.client
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from app.workflows.observation import species_lookup as lookup


KINGFISHER = {
    "id": 2599,
    "name": "Alcedo atthis",
    "preferred_common_name": "普通翠鸟",
    "matched_term": "普通翠鸟",
    "is_active": True,
    "rank": "species",
    "iconic_taxon_id": 3,
    "iconic_taxon_name": "Aves",
    "wikipedia_url": "https://zh.wikipedia.org/wiki/普通翠鸟",
}
BULBUL = {
    **KINGFISHER,
    "id": 14621,
    "name": "Pycnonotus sinensis",
    "preferred_common_name": "白头鹎",
    "matched_term": "白头鹎",
    "wikipedia_url": "http://zh.wikipedia.org/wiki/白頭鵯",
}


def envelope(*rows, **metadata):
    return {"results": list(rows), "page": 1, "per_page": 30, "total_results": len(rows), **metadata}


@pytest.fixture(autouse=True)
def offline_api(monkeypatch):
    """Use an in-memory HTTPS double; a missing fixture fails instead of making a request."""
    replies = {}
    requests = []

    class Response:
        def __init__(self, status, body):
            self.status = status
            self.body = body
            self.length = len(body)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, amount):
            assert amount == lookup._MAX_RESPONSE_BYTES + 1
            data = self.body[:amount]
            self.length -= len(data)
            return data

    class Connection:
        def __init__(self, host, *, timeout):
            assert host == "api.inaturalist.org"
            assert 0 < timeout <= 5

        def request(self, method, target, *, headers):
            assert method == "GET"
            assert headers == {"Accept": "application/json"}
            self.url = urlsplit(target)
            assert not self.url.scheme and not self.url.netloc
            requests.append((self.url.path, parse_qs(self.url.query)))

        def getresponse(self):
            reply = replies[self.url.path]
            if isinstance(reply, Exception):
                raise reply
            status, body = reply if isinstance(reply, tuple) else (200, reply)
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
            return Response(status, body)

        def close(self):
            pass

    monkeypatch.setattr(lookup.http.client, "HTTPSConnection", Connection)
    return replies, requests


@pytest.mark.parametrize(
    ("reported_name", "expected_query", "species"),
    [
        (" 普通翠鸟 ", "普通翠鸟", KINGFISHER),
        ("白头鹎", "白头鹎", BULBUL),
        (" ＡＬＣＥＤＯ\u3000 atthis ", "ALCEDO atthis", KINGFISHER),
    ],
)
def test_finds_exact_species_after_nonmatching_hit_and_enriches_by_id(offline_api, reported_name, expected_query, species):
    replies, requests = offline_api
    unrelated = {**KINGFISHER, "id": 100, "name": "Merops oreobates", "preferred_common_name": "花园翠蜂鸟", "matched_term": "花园翠蜂鸟"}
    taxon_id = species["id"]
    replies["/v1/taxa/autocomplete"] = envelope(unrelated, species)
    replies[f"/v1/taxa/{taxon_id}"] = envelope(
        {**species, "wikipedia_summary": "<p>有趣的鸟 &amp; friends。</p><script>not text</script><p>Another fact.</p>"}
    )

    assert lookup.lookup_species(reported_name) == {
        "status": "matched",
        "id": taxon_id,
        "common_name": species["preferred_common_name"],
        "scientific_name": species["name"],
        "summary": "有趣的鸟 & friends。 Another fact.",
        "source_url": species["wikipedia_url"].replace("http://", "https://"),
        "taxon_url": f"https://www.inaturalist.org/taxa/{taxon_id}",
    }
    assert requests == [
        ("/v1/taxa/autocomplete", {"q": [expected_query], "locale": ["zh-CN"], "rank": ["species"], "is_active": ["true"], "taxon_id": ["3"], "iconic_taxon_id": ["3"], "per_page": ["30"]}),
        (f"/v1/taxa/{taxon_id}", {"locale": ["zh-CN"]}),
    ]


def test_exact_matched_term_is_allowed_but_duplicates_are_not_ambiguous(offline_api):
    replies, requests = offline_api
    row = {**KINGFISHER, "matched_term": "River Kingfisher", "wikipedia_summary": "A bird."}
    replies["/v1/taxa/autocomplete"] = envelope(row, row)
    result = lookup.lookup_species("river  KINGFISHER")
    assert (result["status"], result["id"], result["common_name"], result["summary"]) == ("matched", 2599, "普通翠鸟", "A bird.")
    assert len(requests) == 1


def test_rejects_fuzzy_and_exact_but_ineligible_results(offline_api):
    replies, _ = offline_api
    fuzzy = {**KINGFISHER, "name": "Merops oreobates", "preferred_common_name": "花园翠蜂鸟", "matched_term": "花园翠蜂鸟"}
    exact = {**KINGFISHER, "matched_term": "翠花鸟"}
    replies["/v1/taxa/autocomplete"] = envelope(
        fuzzy,
        {**exact, "is_active": False},
        {**exact, "rank": "genus"},
        {**exact, "iconic_taxon_id": 1, "iconic_taxon_name": "Animalia"},
        {**exact, "iconic_taxon_id": None, "iconic_taxon_name": None},
        {**exact, "iconic_taxon_name": "Mammalia"},
    )
    assert lookup.lookup_species("翠花鸟") == {"status": "unmatched"}


def test_ambiguous_candidates_are_deterministic_bounded_and_not_enriched(offline_api):
    replies, requests = offline_api
    replies["/v1/taxa/autocomplete"] = envelope(*(
        {**KINGFISHER, "id": id_, "name": f"Avis {id_}", "matched_term": "shared name", "wikipedia_url": "https://example.com/wiki/Unsafe"}
        for id_ in range(20, 10, -1)
    ))

    assert lookup.lookup_species("Shared Name") == {
        "status": "ambiguous",
        "candidates": [
            {"id": id_, "common_name": "普通翠鸟", "scientific_name": f"Avis {id_}", "source_url": f"https://www.inaturalist.org/taxa/{id_}"}
            for id_ in range(11, 16)
        ],
    }
    assert len(requests) == 1


@pytest.mark.parametrize("reply", [
    envelope(KINGFISHER, total_results=40),
    envelope(*[KINGFISHER] * 30),
    envelope(KINGFISHER, page=2),
    {"results": [KINGFISHER]},
    envelope(KINGFISHER, None),
    envelope({**KINGFISHER, "id": True}),
    (200, b"not json"),
    (200, b" " * (lookup._MAX_RESPONSE_BYTES + 1)),
    (302, b""),
    (429, b""),
    TimeoutError(),
    http.client.IncompleteRead(b"partial"),
])
def test_search_failures_do_not_become_matches_or_negative_claims(offline_api, reply):
    replies, requests = offline_api
    replies["/v1/taxa/autocomplete"] = reply
    assert lookup.lookup_species("普通翠鸟") == {"status": "unavailable"}
    assert len(requests) == 1


@pytest.mark.parametrize("source_url", [
    "javascript:alert(1)",
    "https://en.wikipedia.org.evil.example/wiki/Fake",
    "https://evil.example@en.wikipedia.org/wiki/Fake",
    "https://en.wikipedia.org\\@evil.example/wiki/Fake",
    "https://en.wikipedia.org/wiki/%2e%2e/%2e%2e/unsafe",
    "https://en.wikipedia.org/wiki/%3cscript%3e",
])
def test_unsafe_source_and_optional_detail_failure_use_taxon_url(offline_api, source_url):
    replies, _ = offline_api
    replies["/v1/taxa/autocomplete"] = envelope({**KINGFISHER, "wikipedia_url": source_url})
    replies["/v1/taxa/2599"] = TimeoutError()

    result = lookup.lookup_species("普通翠鸟")
    assert result["status"] == "matched"
    assert result["source_url"] == result["taxon_url"] == "https://www.inaturalist.org/taxa/2599"
    assert result["summary"] == ""


def test_summary_is_plain_text_and_bounded(offline_api):
    replies, _ = offline_api
    summary = "<style>.hidden{}</style><p>&lt;b&gt; Bird</p>" + "x" * 600
    replies["/v1/taxa/autocomplete"] = envelope({**KINGFISHER, "wikipedia_summary": summary})
    result = lookup.lookup_species("普通翠鸟")
    assert result["summary"].startswith("b Bird ")
    assert len(result["summary"]) == 500
    assert "<" not in result["summary"] and ">" not in result["summary"]
    assert "hidden" not in result["summary"]


def test_blank_and_oversize_input_do_not_call_api(offline_api):
    _, requests = offline_api
    assert lookup.lookup_species("\u3000") == {"status": "unmatched"}
    assert lookup.lookup_species("鸟" * 201) == {"status": "unmatched"}
    assert requests == []


def test_complete_empty_response_is_unmatched(offline_api):
    replies, _ = offline_api
    replies["/v1/taxa/autocomplete"] = envelope()
    assert lookup.lookup_species("unknown bird") == {"status": "unmatched"}
