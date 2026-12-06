import json

import pytest

from app.services.opentargets import OpenTargetsProviderError, search_disease_targets


class FakeResponse:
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

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


def test_open_targets_uses_confirmed_mondo_identifier_and_validates_gene_associations():
    response = FakeResponse({"data": {"disease": {
        "id": "MONDO_0010679", "name": "Duchenne muscular dystrophy",
        "associatedTargets": {"rows": [{"score": 0.86, "target": {
            "id": "ENSG00000198947", "approvedSymbol": "DMD", "approvedName": "dystrophin",
        }}]},
    }}})
    client = FakeClient(response)
    result = search_disease_targets("MONDO:0010679", http_client=client)

    url, kwargs = client.calls[0]
    assert url == "https://api.platform.opentargets.org/api/v4/graphql"
    assert kwargs["json"]["variables"] == {"diseaseId": "MONDO_0010679", "size": 10}
    assert kwargs["timeout"] <= 12 and kwargs["stream"] is True
    assert result["results"][0]["gene_symbol"] == "DMD"
    assert result["results"][0]["association_score"] == 0.86
    assert "not a probability" in result["results"][0]["association_score_interpretation"]
    assert response.closed


def test_open_targets_rejects_unconfirmed_or_malformed_disease_identifiers():
    with pytest.raises(OpenTargetsProviderError, match="researcher-confirmed MONDO"):
        search_disease_targets("MONDO:bad")


def test_open_targets_rejects_unexpected_entity_and_does_not_return_fabricated_targets():
    response = FakeResponse({"data": {"disease": {
        "id": "MONDO_0000001", "name": "Unrelated disease", "associatedTargets": {"rows": []},
    }}})
    with pytest.raises(OpenTargetsProviderError, match="unexpected disease identity"):
        search_disease_targets("MONDO:0010679", http_client=FakeClient(response))
    assert response.closed


def test_open_targets_preserves_empty_as_unknown_not_negative_association():
    result = search_disease_targets("MONDO:0010679", http_client=FakeClient(FakeResponse({"data": {"disease": None}})))
    assert result["results"] == []
    assert "not evidence that no associations exist" in result["limitations"]
