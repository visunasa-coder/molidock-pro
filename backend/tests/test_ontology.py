import json
from types import SimpleNamespace

import pytest

from app.services.ontology import OntologyProviderError, search_mondo_diseases


class FakeResponse:
    status_code = 200
    encoding = "utf-8"
    headers = {}

    def __init__(self, payload):
        self.body = json.dumps(payload).encode("utf-8")
        self.closed = False

    def raise_for_status(self):
        return None

    def iter_content(self, *, chunk_size):
        assert chunk_size == 64 * 1024
        yield self.body

    def close(self):
        self.closed = True


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


def test_mondo_search_uses_fixed_provider_and_returns_unresolved_researcher_confirmable_candidates():
    response = FakeResponse({"response": {"docs": [{
        "label": "Duchenne muscular dystrophy",
        "obo_id": "MONDO:0010679",
        "short_form": "MONDO_0010679",
        "iri": "http://purl.obolibrary.org/obo/MONDO_0010679",
        "synonym": ["DMD", "Duchenne dystrophy"],
        "description": ["Fixture text only."],
        "score": 14.25,
    }]}})
    client = FakeClient(response)

    result = search_mondo_diseases("Duchenne muscular dystrophy", http_client=client)

    url, kwargs = client.calls[0]
    assert url == "https://www.ebi.ac.uk/ols4/api/search"
    assert kwargs["params"]["ontology"] == "mondo"
    assert kwargs["params"]["rows"] == 10
    assert kwargs["timeout"] <= 10
    assert kwargs["stream"] is True
    assert result["results"][0]["obo_id"] == "MONDO:0010679"
    assert result["results"][0]["requires_researcher_confirmation"] is True
    assert result["ambiguous"] is False
    assert response.closed


def test_mondo_search_does_not_return_non_mondo_or_malformed_candidates():
    response = FakeResponse({"response": {"docs": [
        {"label": "Other ontology term", "obo_id": "HP:0000001", "iri": "http://purl.obolibrary.org/obo/HP_0000001"},
        {"label": "Malformed term", "obo_id": "MONDO:nope", "iri": "http://purl.obolibrary.org/obo/MONDO_bad"},
    ]}})
    result = search_mondo_diseases("DMD", http_client=FakeClient(response))
    assert result["results"] == []


def test_mondo_query_is_bounded_and_rejects_query_language_injection():
    with pytest.raises(OntologyProviderError, match="unsupported characters"):
        search_mondo_diseases('DMD" OR *:*')
    with pytest.raises(OntologyProviderError, match="2 to 200"):
        search_mondo_diseases("x")


def test_mondo_provider_caps_streamed_responses_and_closes_them():
    class Oversized(FakeResponse):
        headers = {"Content-Length": "1000001"}

    response = Oversized({})
    with pytest.raises(OntologyProviderError, match="exceeded the permitted size"):
        search_mondo_diseases("DMD", http_client=FakeClient(response))
    assert response.closed
