from types import SimpleNamespace

import pytest
import requests

from app.services import ncbi
from app.services.ncbi import (
    MAX_NCBI_BLAST_RESPONSE_BYTES,
    NCBISequenceTooLongError,
    NCBIServiceError,
    fetch_protein_fasta,
    parse_blast_xml,
    submit_blastp,
)


BLAST_XML = """<?xml version="1.0"?>
<BlastOutput>
  <BlastOutput_iterations>
    <Iteration>
      <Iteration_query-len>100</Iteration_query-len>
      <Iteration_hits>
        <Hit>
          <Hit_def>Example protein [Example organism]</Hit_def>
          <Hit_accession>XP_123</Hit_accession>
          <Hit_len>200</Hit_len>
          <Hit_hsps>
            <Hsp>
              <Hsp_bit-score>80.5</Hsp_bit-score>
              <Hsp_evalue>1e-20</Hsp_evalue>
              <Hsp_query-from>1</Hsp_query-from>
              <Hsp_query-to>50</Hsp_query-to>
              <Hsp_hit-from>10</Hsp_hit-from>
              <Hsp_hit-to>59</Hsp_hit-to>
              <Hsp_identity>40</Hsp_identity>
              <Hsp_positive>45</Hsp_positive>
              <Hsp_gaps>2</Hsp_gaps>
              <Hsp_align-len>50</Hsp_align-len>
            </Hsp>
          </Hit_hsps>
        </Hit>
      </Iteration_hits>
    </Iteration>
  </BlastOutput_iterations>
</BlastOutput>
"""


class FakeResponse:
    text = "RID = TEST123\nRTOE = 12\n"

    def raise_for_status(self) -> None:
        return None


class FakeClient:
    def __init__(self):
        self.payload = None

    def post(self, url: str, *, data: dict, timeout: int) -> FakeResponse:
        self.payload = data
        return FakeResponse()


class FakeFastaResponse:
    def __init__(self, text: str) -> None:
        self.text = text

    def raise_for_status(self) -> None:
        return None


class FakeFastaClient:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls = []

    def get(self, url: str, *, params: dict, timeout: int, stream: bool) -> FakeFastaResponse:
        self.calls.append((url, params, timeout))
        return FakeFastaResponse(self.text)


def test_fetch_protein_fasta_validates_and_preserves_single_record(monkeypatch) -> None:
    monkeypatch.setattr(
        ncbi,
        "get_settings",
        lambda: SimpleNamespace(
            ncbi_base_url="https://eutils.example.org",
            ncbi_timeout_seconds=5,
            ncbi_tool="MoliDockPro",
            ncbi_email="",
            ncbi_api_key="",
            vaccine_max_sequence_aa=5000,
        ),
    )
    client = FakeFastaClient(">NP_123 Example antigen\nACDEF\nGHIKLMNPQRSTVWY\n")

    result = fetch_protein_fasta("NP_123", http_client=client)

    assert result["header"] == "NP_123 Example antigen"
    assert result["sequence"] == "ACDEFGHIKLMNPQRSTVWY"
    assert len(client.calls) == 1
    assert client.calls[0][1]["id"] == "NP_123"


@pytest.mark.parametrize(
    "fasta",
    [
        ">one\nACDEFGHIK\n>two\nLMNPQRSTV",
        ">\nACDEFGHIK",
        ">one\nACDEFGHIKX",
        "not a FASTA record",
    ],
)
def test_fetch_protein_fasta_rejects_malformed_or_unsupported_records(monkeypatch, fasta: str) -> None:
    monkeypatch.setattr(
        ncbi,
        "get_settings",
        lambda: SimpleNamespace(
            ncbi_base_url="https://eutils.example.org",
            ncbi_timeout_seconds=5,
            ncbi_tool="MoliDockPro",
            ncbi_email="",
            ncbi_api_key="",
            vaccine_max_sequence_aa=5000,
        ),
    )
    with pytest.raises(NCBIServiceError):
        fetch_protein_fasta("NP_123", http_client=FakeFastaClient(fasta))


def test_fetch_protein_fasta_rejects_records_above_vaccine_limit(monkeypatch) -> None:
    monkeypatch.setattr(
        ncbi,
        "get_settings",
        lambda: SimpleNamespace(
            ncbi_base_url="https://eutils.example.org",
            ncbi_timeout_seconds=5,
            ncbi_tool="MoliDockPro",
            ncbi_email="",
            ncbi_api_key="",
            vaccine_max_sequence_aa=5,
        ),
    )

    with pytest.raises(NCBISequenceTooLongError, match="5-amino-acid limit"):
        fetch_protein_fasta("NP_123", http_client=FakeFastaClient(">NP_123\nACDEFG"))


def test_parse_blast_xml_normalizes_best_hsp() -> None:
    hits = parse_blast_xml(BLAST_XML)

    assert hits[0]["accession"] == "XP_123"
    assert hits[0]["identityPercent"] == 80.0
    assert hits[0]["positivePercent"] == 90.0
    assert hits[0]["gapPercent"] == 4.0


@pytest.mark.parametrize(
    ("field", "invalid_value"),
    [
        ("Hsp_evalue", "NaN"),
        ("Hsp_bit-score", "Infinity"),
        ("Hsp_identity", "not-an-integer"),
        ("Hsp_align-len", "0"),
        ("Hsp_query-to", "0"),
        ("Hsp_query-to", "101"),
        ("Hsp_hit-to", "201"),
    ],
)
def test_parse_blast_xml_rejects_invalid_alignment_values(field: str, invalid_value: str) -> None:
    malformed = BLAST_XML.replace(
        f"<{field}>{_valid_value(field)}</{field}>",
        f"<{field}>{invalid_value}</{field}>",
    )

    with pytest.raises(NCBIServiceError):
        parse_blast_xml(malformed)


def _valid_value(field: str) -> str:
    return {
        "Hsp_evalue": "1e-20",
        "Hsp_bit-score": "80.5",
        "Hsp_identity": "40",
        "Hsp_align-len": "50",
        "Hsp_query-to": "50",
        "Hsp_hit-to": "59",
    }[field]


def test_parse_blast_xml_rejects_malformed_xml_without_echoing_provider_body() -> None:
    with pytest.raises(NCBIServiceError, match="malformed XML") as error:
        parse_blast_xml("CONFIDENTIAL_PROVIDER_RESPONSE <broken>")
    assert "CONFIDENTIAL_PROVIDER_RESPONSE" not in str(error.value)


def test_parse_blast_xml_rejects_dtd_and_entity_declarations() -> None:
    with pytest.raises(NCBIServiceError, match="declarations are not permitted"):
        parse_blast_xml('<!DOCTYPE BlastOutput [<!ENTITY x "expanded">]><BlastOutput>&x;</BlastOutput>')


def test_parse_blast_xml_rejects_query_length_exceeding_alignment_bounds() -> None:
    malformed = BLAST_XML.replace(
        "<Iteration_query-len>100</Iteration_query-len>",
        "<Iteration_query-len>not-an-integer</Iteration_query-len>",
    )
    with pytest.raises(NCBIServiceError, match="invalid query length"):
        parse_blast_xml(malformed)


def test_parse_blast_xml_limits_returned_hit_count(monkeypatch) -> None:
    hit_start = BLAST_XML.index("        <Hit>")
    hit_end = BLAST_XML.index("        </Hit>", hit_start) + len("        </Hit>")
    hit_record = BLAST_XML[hit_start:hit_end]
    too_many = BLAST_XML.replace("      </Iteration_hits>", f"{hit_record}\n      </Iteration_hits>")
    monkeypatch.setattr(ncbi, "MAX_NCBI_BLAST_HITS", 1)

    with pytest.raises(NCBIServiceError, match="too many hit records"):
        parse_blast_xml(too_many)


class StreamResponse:
    def __init__(self, text: str = "", *, chunks: list[bytes] | None = None, content_length: str | None = None):
        self.text = text
        self._chunks = chunks if chunks is not None else [text.encode("utf-8")]
        self.headers = {"Content-Length": content_length} if content_length is not None else {}
        self.encoding = "utf-8"
        self.closed = False

    def raise_for_status(self) -> None:
        return None

    def iter_content(self, *, chunk_size: int):
        assert chunk_size == 64 * 1024
        yield from self._chunks

    def close(self) -> None:
        self.closed = True


class BlastPollingClient:
    def __init__(self, status: StreamResponse, result: StreamResponse | None = None):
        self.status = status
        self.result = result
        self.calls = []

    def get(self, url: str, *, params: dict, timeout: int, stream: bool):
        self.calls.append((params, stream))
        return self.status if params.get("FORMAT_OBJECT") == "SearchInfo" else self.result


class ProteinSearchClient:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url: str, *, params: dict, timeout: int, stream: bool):
        self.calls.append((url, params, stream))
        return self.responses.pop(0)


def _set_blast_settings(monkeypatch) -> None:
    monkeypatch.setattr(
        ncbi,
        "get_settings",
        lambda: SimpleNamespace(ncbi_blast_url="https://blast.example.org", ncbi_timeout_seconds=5),
    )


def _set_ncbi_search_settings(monkeypatch) -> None:
    monkeypatch.setattr(
        ncbi,
        "get_settings",
        lambda: SimpleNamespace(
            ncbi_base_url="https://eutils.example.org",
            ncbi_timeout_seconds=5,
            ncbi_tool="MoliDockPro",
            ncbi_email="",
            ncbi_api_key="",
        ),
    )


def test_polling_blast_uses_bounded_stream_and_closes_responses(monkeypatch) -> None:
    _set_blast_settings(monkeypatch)
    status = StreamResponse("Status=READY\nThereAreHits=yes\n")
    result = StreamResponse(BLAST_XML)
    client = BlastPollingClient(status, result)

    response = ncbi.get_blastp_result("TEST123", http_client=client)

    assert response["status"] == "completed"
    assert len(response["hits"]) == 1
    assert status.closed and result.closed
    assert all(streaming for _params, streaming in client.calls)


def test_blast_status_response_exceeding_declared_limit_is_rejected_and_closed(monkeypatch) -> None:
    _set_blast_settings(monkeypatch)
    status = StreamResponse("", content_length=str(MAX_NCBI_BLAST_RESPONSE_BYTES + 1))
    client = BlastPollingClient(status)

    with pytest.raises(NCBIServiceError, match="exceeded the permitted size"):
        ncbi.get_blastp_result("TEST123", http_client=client)

    assert status.closed
    assert len(client.calls) == 1


def test_blast_status_response_exceeding_stream_limit_is_rejected(monkeypatch) -> None:
    _set_blast_settings(monkeypatch)
    status = StreamResponse(chunks=[b"x" * MAX_NCBI_BLAST_RESPONSE_BYTES, b"y"])
    client = BlastPollingClient(status)

    with pytest.raises(NCBIServiceError, match="exceeded the permitted size"):
        ncbi.get_blastp_result("TEST123", http_client=client)

    assert status.closed


def test_blast_poll_rejects_invalid_persisted_request_id_before_network_call(monkeypatch) -> None:
    _set_blast_settings(monkeypatch)
    client = BlastPollingClient(StreamResponse("Status=WAITING"))

    with pytest.raises(NCBIServiceError, match="request ID is invalid"):
        ncbi.get_blastp_result("BAD RID", http_client=client)

    assert client.calls == []


def test_fetch_protein_fasta_streams_and_caps_provider_response(monkeypatch) -> None:
    monkeypatch.setattr(
        ncbi,
        "get_settings",
        lambda: SimpleNamespace(
            ncbi_base_url="https://eutils.example.org",
            ncbi_timeout_seconds=5,
            ncbi_tool="MoliDockPro",
            ncbi_email="",
            ncbi_api_key="",
            vaccine_max_sequence_aa=5,
        ),
    )
    response = StreamResponse("", content_length="70000")

    class Client:
        def get(self, *_args, **kwargs):
            assert kwargs["stream"] is True
            return response

    with pytest.raises(NCBIServiceError, match="exceeded the permitted size"):
        fetch_protein_fasta("NP_123", http_client=Client())

    assert response.closed


def test_ncbi_protein_search_streams_and_validates_records(monkeypatch) -> None:
    _set_ncbi_search_settings(monkeypatch)
    search = StreamResponse('{"esearchresult":{"idlist":["123","456"]}}')
    summary = StreamResponse(
        '{"result":{"123":{"caption":"NP_123","title":"Test protein",'
        '"organism":"Test organism","slen":321,"updatedate":"2026/01/01"},'
        '"456":{"caption":"XP_456","title":"Another protein",'
        '"organism":"Test organism","slen":654,"updatedate":"2026/01/02"}}}'
    )
    client = ProteinSearchClient(search, summary)

    results = ncbi.search_proteins("test protein", limit=2, http_client=client)

    assert [item["accession"] for item in results] == ["NP_123", "XP_456"]
    assert [item["length"] for item in results] == [321, 654]
    assert all(streaming for _url, _params, streaming in client.calls)
    assert search.closed and summary.closed


def test_human_protein_search_adds_organism_filter_and_marks_candidate_relevance(monkeypatch):
    _set_ncbi_search_settings(monkeypatch)
    search = StreamResponse('{"esearchresult":{"idlist":["123","456"]}}')
    summary = StreamResponse(
        '{"result":{"123":{"caption":"NP_000198","accessionversion":"NP_000198.1",'
        '"title":"Insulin preproprotein","organism":"Homo sapiens","slen":110,"updatedate":"2026/01/01"},'
        '"456":{"caption":"XP_456","accessionversion":"XP_456.1",'
        '"title":"Insulin-like growth factor","organism":"Mus musculus","slen":200,"updatedate":"2026/01/02"}}}'
    )
    client = ProteinSearchClient(search, summary)

    results = ncbi.search_proteins("human insulin", http_client=client)

    assert client.calls[0][1]["term"] == '"insulin"[Title] AND "Homo sapiens"[Organism]'
    assert results[0]["accession_version"] == "NP_000198.1"
    assert results[0]["organism"] == "Homo sapiens"
    assert "organism_exact_match" in results[0]["match_reasons"]
    assert all(result["requires_researcher_confirmation"] for result in results)
    assert results[0]["relevance_category"] == "organism_and_title_match"


def test_exact_versioned_accession_search_uses_accession_field(monkeypatch):
    _set_ncbi_search_settings(monkeypatch)
    search = StreamResponse('{"esearchresult":{"idlist":["123"]}}')
    summary = StreamResponse(
        '{"result":{"123":{"caption":"NP_000198","accessionversion":"NP_000198.1",'
        '"title":"Insulin preproprotein","organism":"Homo sapiens","slen":110,"updatedate":"2026/01/01"}}}'
    )
    client = ProteinSearchClient(search, summary)
    results = ncbi.search_proteins("NP_000198.1", http_client=client)
    assert client.calls[0][1]["term"] == '"NP_000198.1"[Accession]'
    assert results[0]["relevance_category"] == "exact_accession"
    assert results[0]["length"] == 110


@pytest.mark.parametrize(
    "search_payload",
    [
        '{"esearchresult":{"idlist":["123; DROP TABLE"]}}',
        '{"esearchresult":{"idlist":["123","123"]}}',
        '{"esearchresult":{"idlist":["1","2","3"]}}',
        '{"unexpected":{}}',
    ],
)
def test_ncbi_protein_search_rejects_malformed_identifier_lists(monkeypatch, search_payload: str) -> None:
    _set_ncbi_search_settings(monkeypatch)
    search = StreamResponse(search_payload)
    client = ProteinSearchClient(search)

    with pytest.raises(NCBIServiceError, match="invalid protein search response"):
        ncbi.search_proteins("test protein", limit=2, http_client=client)

    assert search.closed
    assert len(client.calls) == 1


def test_ncbi_protein_search_rejects_oversized_json_before_parsing(monkeypatch) -> None:
    _set_ncbi_search_settings(monkeypatch)
    response = StreamResponse("", content_length=str(ncbi.MAX_NCBI_SEARCH_RESPONSE_BYTES + 1))
    client = ProteinSearchClient(response)

    with pytest.raises(NCBIServiceError, match="exceeded the permitted size"):
        ncbi.search_proteins("test protein", http_client=client)

    assert response.closed


def test_ncbi_protein_search_rejects_malformed_summary_values(monkeypatch) -> None:
    _set_ncbi_search_settings(monkeypatch)
    search = StreamResponse('{"esearchresult":{"idlist":["123"]}}')
    summary = StreamResponse(
        '{"result":{"123":{"caption":"NP_123","title":[],"organism":"Test",'
        '"slen":321,"updatedate":"2026/01/01"}}}'
    )
    client = ProteinSearchClient(search, summary)

    with pytest.raises(NCBIServiceError, match="invalid protein summary response"):
        ncbi.search_proteins("test protein", http_client=client)

    assert search.closed and summary.closed


def test_submit_blastp_extracts_rid_and_uses_blastp() -> None:
    client = FakeClient()
    result = submit_blastp(
        "SLYNTVATLYCVHQRIDV",
        database="swissprot",
        http_client=client,
    )

    assert result["rid"] == "TEST123"
    assert result["estimatedSeconds"] == 12
    assert client.payload["PROGRAM"] == "blastp"
    assert client.payload["DATABASE"] == "swissprot"


def test_ncbi_transport_errors_do_not_expose_credentials(monkeypatch) -> None:
    monkeypatch.setattr(
        ncbi,
        "get_settings",
        lambda: SimpleNamespace(
            ncbi_tool="MoliDockPro",
            ncbi_email="",
            ncbi_blast_url="https://blast.example.org",
            ncbi_timeout_seconds=5,
        ),
    )

    class FailingClient:
        def post(self, *_args, **_kwargs):
            raise requests.HTTPError("request failed: https://example.org/?api_key=SECRET_VALUE")

    with pytest.raises(NCBIServiceError) as error:
        submit_blastp("ACDEFGHIK", http_client=FailingClient())
    assert "SECRET_VALUE" not in str(error.value)
    assert "api_key" not in str(error.value)


def test_invalid_blast_response_does_not_echo_provider_body() -> None:
    class SensitiveResponse:
        text = "submitted-sequence=CONFIDENTIAL_SEQUENCE"

        def raise_for_status(self) -> None:
            return None

    class SensitiveClient:
        def post(self, *_args, **_kwargs):
            return SensitiveResponse()

    with pytest.raises(NCBIServiceError) as error:
        submit_blastp("ACDEFGHIK", http_client=SensitiveClient())
    assert "CONFIDENTIAL_SEQUENCE" not in str(error.value)
