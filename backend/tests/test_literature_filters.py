import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.schemas_research import LiteratureSearchRequest
from app.services.literature import _strip_official_pubmed_doctype, build_pubmed_query, search_pubmed


class Response:
    headers = {}
    encoding = "utf-8"

    def __init__(self, body):
        self.body = body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode("utf-8")

    def raise_for_status(self):
        return None

    def iter_content(self, chunk_size):
        yield self.body

    def close(self):
        return None


def test_only_canonical_ncbi_pubmed_doctype_is_stripped():
    canonical = (
        '<?xml version="1.0" ?>\n'
        '<!DOCTYPE PubmedArticleSet PUBLIC "-//NLM//DTD PubMedArticle, 1st January 2025//EN" '
        '"https://dtd.nlm.nih.gov/ncbi/pubmed/out/pubmed_250101.dtd">\n'
        '<PubmedArticleSet />'
    )
    parsed = _strip_official_pubmed_doctype(canonical)
    assert "<!DOCTYPE" not in parsed
    assert parsed.startswith('<?xml version="1.0" ?>')
    for unsafe in (
        '<!DOCTYPE PubmedArticleSet SYSTEM "https://attacker.invalid/evil.dtd"><PubmedArticleSet/>',
        '<!DOCTYPE PubmedArticleSet [<!ENTITY x "expanded">]><PubmedArticleSet>&x;</PubmedArticleSet>',
        '<!ENTITY x "expanded"><PubmedArticleSet/>',
    ):
        with pytest.raises(ValueError, match="unsafe XML"):
            _strip_official_pubmed_doctype(unsafe)


def test_build_pubmed_query_includes_reproducible_publication_date_filter():
    assert build_pubmed_query("  EGFR inhibitor  ", year_from=2019, year_to=2024) == (
        "(EGFR inhibitor) AND (2019:2024[dp])"
    )
    assert build_pubmed_query(" EGFR inhibitor ") == "EGFR inhibitor"


def test_build_pubmed_query_supports_validated_organism_and_year_filters():
    assert build_pubmed_query(" EGFR ", organism="Homo sapiens", year_from=2020, year_to=2024) == (
        '(EGFR) AND "Homo sapiens"[Organism] AND (2020:2024[dp])'
    )
    assert build_pubmed_query("EGFR", organism="Homo sapiens") == '(EGFR) AND "Homo sapiens"[Organism]'
    for unsafe in ('human" OR cancer[All Fields]', "", "   ", "x" * 121):
        with pytest.raises(ValueError):
            build_pubmed_query("target", organism=unsafe)


def test_build_pubmed_query_supports_disease_compound_and_target_indexes():
    assert build_pubmed_query(
        "kinase inhibitor", disease="breast neoplasms", compound="gefitinib", target="EGFR",
    ) == (
        '(kinase inhibitor) AND "breast neoplasms"[MeSH Terms] '
        'AND "gefitinib"[Substance Name] AND "EGFR"[Title/Abstract]'
    )
    for field in ("disease", "compound", "target"):
        with pytest.raises(ValueError):
            build_pubmed_query("target", **{field: 'EGFR" OR cancer[All Fields]'})


def test_literature_request_validates_added_filters_and_complete_query_size():
    request = LiteratureSearchRequest(
        query="EGFR", disease="breast neoplasms", compound="gefitinib", target="EGFR",
    )
    assert (request.disease, request.compound, request.target) == (
        "breast neoplasms", "gefitinib", "EGFR",
    )
    for field in ("disease", "compound", "target"):
        with pytest.raises(ValidationError):
            LiteratureSearchRequest(query="EGFR", **{field: 'EGFR" OR cancer[All Fields]'})
    with pytest.raises(ValidationError):
        LiteratureSearchRequest(
            query="EGFR", disease="d" * 100, compound="c" * 100,
            target="t" * 100, organism="Homo sapiens",
        )


def test_literature_request_validates_organism_filter_and_total_query_length():
    assert LiteratureSearchRequest(query="target", organism="Homo sapiens").organism == "Homo sapiens"
    with pytest.raises(ValidationError):
        LiteratureSearchRequest(query="target", organism='human" OR cancer[All Fields]')
    with pytest.raises(ValidationError):
        LiteratureSearchRequest(query="x" * 285, organism="Homo sapiens", year_from=2020, year_to=2024)


@pytest.mark.parametrize(
    "year_from,year_to",
    [(2019, None), (None, 2024), (2025, 2024), (True, 2024), (1799, 2024), (2024, 2101)],
)
def test_build_pubmed_query_rejects_incomplete_or_invalid_year_ranges(year_from, year_to):
    with pytest.raises(ValueError):
        build_pubmed_query("target", year_from=year_from, year_to=year_to)


def test_literature_request_validates_paired_publication_years():
    valid = LiteratureSearchRequest(query="target", year_from=2019, year_to=2024)
    assert (valid.year_from, valid.year_to) == (2019, 2024)
    with pytest.raises(ValidationError):
        LiteratureSearchRequest(query="target", year_from=2019)
    with pytest.raises(ValidationError):
        LiteratureSearchRequest(query="target", year_from=2025, year_to=2024)


def test_pubmed_adapter_sends_year_and_organism_filters_and_records_provenance(monkeypatch):
    bodies = [
        {"esearchresult": {"idlist": ["42"]}},
        '<?xml version="1.0" ?><!DOCTYPE PubmedArticleSet PUBLIC "-//NLM//DTD PubMedArticle, 1st January 2025//EN" "https://dtd.nlm.nih.gov/ncbi/pubmed/out/pubmed_250101.dtd"><PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>42</PMID><Article><Abstract><AbstractText>Study abstract.</AbstractText></Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>',
        {"result": {"uids": ["42"], "42": {"title": "Target study", "pubdate": "2022 Jun"}}},
    ]

    class Client:
        def __init__(self):
            self.calls = []

        def get(self, url, *, params, **_kwargs):
            self.calls.append((url, params))
            return Response(bodies[len(self.calls) - 1])

    client = Client()
    monkeypatch.setattr(
        "app.services.literature.get_settings",
        lambda: SimpleNamespace(
            ncbi_base_url="https://eutils.ncbi.nlm.nih.gov/entrez/eutils",
            ncbi_timeout_seconds=5,
            ncbi_tool="test",
            ncbi_email="",
            ncbi_api_key="",
        ),
    )

    rows = search_pubmed("target", year_from=2020, year_to=2024, organism="Mus musculus", http_client=client)

    assert client.calls[0][1]["term"] == '(target) AND "Mus musculus"[Organism] AND (2020:2024[dp])'
    assert len(rows) == 1
    assert rows[0]["year"] == 2022
    assert rows[0]["metadata"]["publication_year_filter"] == [2020, 2024]
    assert rows[0]["metadata"]["organism_filter"] == "Mus musculus"


def test_pubmed_adapter_sends_disease_compound_target_filters_and_records_them(monkeypatch):
    bodies = [
        {"esearchresult": {"idlist": ["42"]}},
        '<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>42</PMID><Article><Abstract><AbstractText>Study abstract.</AbstractText></Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>',
        {"result": {"uids": ["42"], "42": {"title": "Target study", "pubdate": "2022 Jun"}}},
    ]

    class Client:
        def __init__(self):
            self.calls = []

        def get(self, url, *, params, **_kwargs):
            self.calls.append((url, params))
            return Response(bodies[len(self.calls) - 1])

    client = Client()
    monkeypatch.setattr(
        "app.services.literature.get_settings",
        lambda: SimpleNamespace(
            ncbi_base_url="https://eutils.ncbi.nlm.nih.gov/entrez/eutils",
            ncbi_timeout_seconds=5, ncbi_tool="test", ncbi_email="", ncbi_api_key="",
        ),
    )
    rows = search_pubmed(
        "kinase", disease="breast neoplasms", compound="gefitinib", target="EGFR", http_client=client,
    )
    assert client.calls[0][1]["term"] == (
        '(kinase) AND "breast neoplasms"[MeSH Terms] '
        'AND "gefitinib"[Substance Name] AND "EGFR"[Title/Abstract]'
    )
    assert rows[0]["metadata"]["disease_filter"] == "breast neoplasms"
    assert rows[0]["metadata"]["compound_filter"] == "gefitinib"
    assert rows[0]["metadata"]["target_filter"] == "EGFR"
