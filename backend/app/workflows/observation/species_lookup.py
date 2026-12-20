"""Exact, read-only lookup of active bird species in iNaturalist."""

import http.client
import json
import re
import unicodedata
from html.parser import HTMLParser
from urllib.parse import unquote, urlencode, urlsplit, urlunsplit


_API_HOST = "api.inaturalist.org"
_TIMEOUT_SECONDS = 3
_MAX_RESPONSE_BYTES = 512 * 1024
_SEARCH_LIMIT = 30
_MAX_CANDIDATES = 5
_MAX_NAME_LENGTH = 200
_MAX_SUMMARY_LENGTH = 500
_AVES_ID = 3
_WIKIPEDIA_HOST = re.compile(r"(?:[a-z0-9]+(?:-[a-z0-9]+)*\.)?(?:m\.)?wikipedia\.org")


def _get_json(path: str, params: dict) -> object:
    # HTTPSConnection verifies TLS, uses only this host, and never follows redirects.
    connection = http.client.HTTPSConnection(_API_HOST, timeout=_TIMEOUT_SECONDS)
    try:
        connection.request("GET", f"/v1{path}?{urlencode(params)}", headers={"Accept": "application/json"})
        with connection.getresponse() as response:
            if response.status != 200:
                raise ValueError("iNaturalist returned a non-success status")
            body = response.read(_MAX_RESPONSE_BYTES + 1)
            if len(body) > _MAX_RESPONSE_BYTES or response.length not in (None, 0):
                raise ValueError("iNaturalist response was oversized or truncated")
            return json.loads(body)
    finally:
        connection.close()


def _read_results(path: str, params: dict, limit: int) -> list[dict] | None:
    try:
        data = _get_json(path, params)
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("page", 1) != 1:
        return None
    rows, total = data.get("results"), data.get("total_results")
    # Autocomplete is capped. Never infer uniqueness from a partial result set.
    if (
        not isinstance(rows, list)
        or type(total) is not int
        or not (len(rows) == total <= limit)
        or not all(isinstance(row, dict) for row in rows)
    ):
        return None
    return rows


def _display_name(value: object) -> str:
    if not isinstance(value, str) or len(value) > _MAX_NAME_LENGTH:
        return ""
    name = " ".join(value.split())
    if any(not char.isprintable() or char in "<>" for char in name):
        return ""
    return name


def _name_key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _taxon_id(row: dict) -> int | None:
    value = row.get("id")
    return value if type(value) is int and value > 0 else None


def _is_active_bird_species(row: dict) -> bool:
    if row.get("is_active") is not True or row.get("rank") != "species":
        return False
    iconic_id = row.get("iconic_taxon_id")
    iconic_name = row.get("iconic_taxon_name")
    if iconic_id is None:
        return iconic_name == "Aves"
    return type(iconic_id) is int and iconic_id == _AVES_ID and iconic_name in (None, "Aves")


def _is_safe_url_text(value: str) -> bool:
    return not any(char.isspace() or char in '\\<>"' or unicodedata.category(char).startswith("C") for char in value)


def _wikipedia_url(value: object) -> str | None:
    if not isinstance(value, str) or not 0 < len(value) <= 2048 or not _is_safe_url_text(value):
        return None
    try:
        url = urlsplit(value)
        path = unquote(url.path, errors="strict")
    except ValueError:
        return None
    if (
        url.scheme not in ("https", "http")
        or not _WIKIPEDIA_HOST.fullmatch(url.netloc.lower())
        or not path.startswith("/wiki/")
        or not path.removeprefix("/wiki/").strip("/")
        or not _is_safe_url_text(path)
        or any(segment in (".", "..") for segment in path.split("/"))
    ):
        return None
    return urlunsplit(("https", url.netloc.lower(), url.path, "", ""))


class _SummaryText(HTMLParser):
    _BLOCKS = {"br", "div", "li", "p", "section", "tr"}
    _HIDDEN = {"script", "style", "template"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in self._HIDDEN:
            self.hidden.append(tag)
        elif not self.hidden and tag in self._BLOCKS:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if self.hidden and tag == self.hidden[-1]:
            self.hidden.pop()
        elif not self.hidden and tag in self._BLOCKS:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def _summary(value: object) -> str:
    if not isinstance(value, str) or not value:
        return ""
    parser = _SummaryText()
    try:
        parser.feed(value)
        parser.close()
    except (AssertionError, ValueError):
        return ""
    text = "".join(
        char if char.isprintable() and char not in "<>" else " "
        for char in "".join(parser.parts)
    )
    return " ".join(text.split())[:_MAX_SUMMARY_LENGTH].rstrip()


def lookup_species(reported_name: str) -> dict:
    """Resolve an exact name; upstream failures are reported as unavailable."""
    name = unicodedata.normalize("NFKC", _display_name(reported_name))
    if not name or len(name) > _MAX_NAME_LENGTH or any(unicodedata.category(char).startswith("C") for char in name):
        return {"status": "unmatched"}
    key = _name_key(name)
    rows = _read_results(
        "/taxa/autocomplete",
        {
            "q": name,
            "locale": "zh-CN",
            "rank": "species",
            "is_active": "true",
            "taxon_id": _AVES_ID,
            "iconic_taxon_id": _AVES_ID,
            "per_page": _SEARCH_LIMIT,
        },
        _SEARCH_LIMIT,
    )
    # A response at the autocomplete cap may represent only the top hits.
    if rows is None or len(rows) == _SEARCH_LIMIT:
        return {"status": "unavailable"}

    matches = {}
    for row in rows:
        if not _is_active_bird_species(row):
            continue
        scientific = _display_name(row.get("name"))
        common = _display_name(row.get("preferred_common_name"))
        matched_term = _display_name(row.get("matched_term"))
        taxon_id = _taxon_id(row)
        if not scientific or taxon_id is None:
            return {"status": "unavailable"}
        if key not in {_name_key(term) for term in (scientific, common, matched_term) if term}:
            continue
        taxon_url = f"https://www.inaturalist.org/taxa/{taxon_id}"
        candidate = {
            "id": taxon_id,
            "common_name": common or scientific,
            "scientific_name": scientific,
            "source_url": _wikipedia_url(row.get("wikipedia_url")) or taxon_url,
        }
        matches.setdefault(taxon_id, (candidate, row, taxon_url))

    if not matches:
        return {"status": "unmatched"}
    if len(matches) > 1:
        return {"status": "ambiguous", "candidates": [matches[id_][0] for id_ in sorted(matches)[:_MAX_CANDIDATES]]}

    candidate, row, taxon_url = next(iter(matches.values()))
    summary = _summary(row.get("wikipedia_summary"))
    if not summary:
        # Autocomplete normally omits the summary. Detail is optional: a
        # failure here cannot undo an exact match from a complete search.
        details = _read_results(f"/taxa/{candidate['id']}", {"locale": "zh-CN"}, 1)
        if details and _taxon_id(details[0]) == candidate["id"] and _is_active_bird_species(details[0]):
            summary = _summary(details[0].get("wikipedia_summary"))
            candidate["source_url"] = _wikipedia_url(details[0].get("wikipedia_url")) or candidate["source_url"]
    return {"status": "matched", **candidate, "summary": summary, "taxon_url": taxon_url}
