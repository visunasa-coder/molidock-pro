import csv
import io
import math
from typing import Any

import requests

from app.config import get_settings


IEDB_PROVIDER_NAME = "IEDB Analysis Resource"
IEDB_PROVIDER_URL = "https://tools.iedb.org/main/tools-api/"
VALID_AMINO_ACIDS = frozenset("ACDEFGHIKLMNPQRSTVWY")
MAX_IEDB_RESPONSE_BYTES = 20 * 1024 * 1024


class IEDBPredictionError(RuntimeError):
    pass


def predict_mhc_binding(
    *,
    sequence: str,
    mhc_class: str,
    alleles: list[str],
    peptide_length: int,
    method: str,
    rank_threshold: float,
    result_limit: int,
    http_client: Any | None = None,
) -> dict:
    settings = get_settings()
    endpoint = "mhci" if mhc_class == "mhc-i" else "mhcii"
    payload = {
        "method": method,
        "sequence_text": sequence,
        "allele": ",".join(alleles),
        "length": (
            ",".join([str(peptide_length)] * len(alleles))
            if mhc_class == "mhc-i"
            else str(peptide_length)
        ),
    }
    text = _post_tsv(
        endpoint,
        payload,
        http_client=http_client,
        base_url=settings.iedb_tools_base_url,
        timeout_seconds=settings.iedb_timeout_seconds,
    )
    predictions = parse_mhc_tsv(
        text,
        mhc_class=mhc_class,
        rank_threshold=rank_threshold,
    )
    _validate_predictions_against_sequence(
        predictions,
        sequence=sequence,
        alleles=alleles,
        peptide_length=peptide_length,
    )
    if any(not 0 <= item["rankPercent"] <= 100 for item in predictions):
        raise IEDBPredictionError("IEDB returned an out-of-range percentile rank.")
    predictions.sort(key=lambda item: (item["rankPercent"], item["allele"], item["start"]))

    return {
        "provider": IEDB_PROVIDER_NAME,
        "providerUrl": IEDB_PROVIDER_URL,
        "predictor": mhc_class,
        "method": method,
        "alleles": alleles,
        "peptideLength": peptide_length,
        "rankThreshold": rank_threshold,
        "totalPredictions": len(predictions),
        "binderCount": sum(item["isBinder"] for item in predictions),
        "returnedPredictions": min(len(predictions), result_limit),
        "results": predictions[:result_limit],
        "scientificNote": (
            "Percentile rank is a prioritization metric, not experimental evidence of "
            "immunogenicity or protection."
        ),
    }


def predict_bcell_epitopes(
    *,
    sequence: str,
    method: str,
    http_client: Any | None = None,
) -> dict:
    settings = get_settings()
    text = _post_tsv(
        "bcell",
        {"method": method, "sequence_text": sequence},
        http_client=http_client,
        base_url=settings.iedb_tools_base_url,
        timeout_seconds=settings.iedb_timeout_seconds,
    )
    residues, regions = parse_bcell_tsv(text)
    if len(residues) != len(sequence) or any(
        item["position"] != index + 1 or item["residue"] != residue
        for index, (item, residue) in enumerate(zip(residues, sequence))
    ):
        raise IEDBPredictionError("IEDB B-cell response did not match the submitted sequence.")

    return {
        "provider": IEDB_PROVIDER_NAME,
        "providerUrl": IEDB_PROVIDER_URL,
        "predictor": "b-cell",
        "method": method,
        "sequenceLength": len(residues),
        "epitopeResidueCount": sum(item["isEpitope"] for item in residues),
        "regionCount": len(regions),
        "regions": regions,
        "residues": residues,
        "scientificNote": (
            "Predicted linear B-cell regions require structural, accessibility, and "
            "experimental validation."
        ),
    }


def predict_mhci_processing(
    *,
    sequence: str,
    alleles: list[str],
    peptide_length: int,
    result_limit: int,
    http_client: Any | None = None,
) -> dict:
    settings = get_settings()
    text = _post_tsv(
        "processing",
        {
            "method": "recommended",
            "sequence_text": sequence,
            "allele": ",".join(alleles),
            "length": ",".join([str(peptide_length)] * len(alleles)),
        },
        http_client=http_client,
        base_url=settings.iedb_tools_base_url,
        timeout_seconds=settings.iedb_timeout_seconds,
    )
    predictions = parse_processing_tsv(text)
    _validate_predictions_against_sequence(
        predictions,
        sequence=sequence,
        alleles=alleles,
        peptide_length=peptide_length,
    )
    predictions.sort(key=lambda item: (-item["totalScore"], item["allele"], item["start"]))
    return {
        "provider": IEDB_PROVIDER_NAME,
        "providerUrl": IEDB_PROVIDER_URL,
        "predictor": "mhc-i-processing",
        "method": "recommended",
        "alleles": alleles,
        "peptideLength": peptide_length,
        "totalPredictions": len(predictions),
        "returnedPredictions": min(len(predictions), result_limit),
        "results": predictions[:result_limit],
        "scientificNote": (
            "Processing scores combine modeled proteasomal cleavage, TAP transport, and "
            "MHC binding; they are not experimental presentation measurements."
        ),
    }


def parse_mhc_tsv(text: str, *, mhc_class: str, rank_threshold: float) -> list[dict]:
    rows = _read_tsv(text)
    rank_column = "percentile_rank" if mhc_class == "mhc-i" else "rank"
    required = {"allele", "start", "end", "length", "peptide", rank_column}
    _require_columns(rows, required)

    predictions = []
    for row in rows:
        rank = _required_float(row, rank_column)
        peptide = (row.get("peptide") or "").strip().upper()
        prediction = {
            "allele": (row.get("allele") or "").strip(),
            "sequenceNumber": _required_int(row, "seq_num"),
            "start": _required_int(row, "start"),
            "end": _required_int(row, "end"),
            "length": _required_int(row, "length"),
            "peptide": peptide,
            "core": (row.get("core") or row.get("core_peptide") or peptide).strip().upper(),
            "score": _optional_float(row.get("score")),
            "affinityNm": _optional_float(row.get("ic50")),
            "rankPercent": rank,
            "isBinder": rank <= rank_threshold,
        }
        _validate_prediction_coordinates(prediction)
        predictions.append(prediction)
    return predictions


def parse_processing_tsv(text: str) -> list[dict]:
    rows = _read_tsv(text)
    _require_columns(
        rows,
        {
            "allele",
            "seq_num",
            "start",
            "end",
            "length",
            "peptide",
            "proteasome_score",
            "tap_score",
            "mhc_score",
            "processing_score",
            "total_score",
            "ic50_score",
        },
    )
    predictions = [
        {
            "allele": (row.get("allele") or "").strip(),
            "sequenceNumber": _required_int(row, "seq_num"),
            "start": _required_int(row, "start"),
            "end": _required_int(row, "end"),
            "length": _required_int(row, "length"),
            "peptide": row["peptide"],
            "proteasomeScore": _required_float(row, "proteasome_score"),
            "tapScore": _required_float(row, "tap_score"),
            "mhcScore": _required_float(row, "mhc_score"),
            "processingScore": _required_float(row, "processing_score"),
            "totalScore": _required_float(row, "total_score"),
            "affinityNm": _required_float(row, "ic50_score"),
        }
        for row in rows
    ]
    for prediction in predictions:
        _validate_prediction_coordinates(prediction)
    return predictions


def parse_bcell_tsv(text: str) -> tuple[list[dict], list[dict]]:
    rows = _read_tsv(text)
    _require_columns(rows, {"Position", "Residue", "Score", "Assignment"})

    residues = []
    for row in rows:
        residues.append(
            {
                "position": _required_int(row, "Position") + 1,
                "residue": row["Residue"],
                "score": _required_float(row, "Score"),
                "isEpitope": row["Assignment"].strip().upper() == "E",
            }
        )

    regions = []
    active: list[dict] = []
    for residue in residues:
        if residue["isEpitope"]:
            active.append(residue)
            continue
        if active:
            regions.append(_build_bcell_region(active))
            active = []
    if active:
        regions.append(_build_bcell_region(active))

    return residues, regions


def _post_tsv(
    endpoint: str,
    payload: dict[str, str],
    *,
    http_client: Any | None,
    base_url: str,
    timeout_seconds: int,
) -> str:
    client = http_client or requests
    url = f"{base_url.rstrip('/')}/{endpoint}/"
    response = None
    try:
        response = client.post(url, data=payload, timeout=timeout_seconds, stream=True)
        response.raise_for_status()
    except requests.RequestException:
        close = getattr(response, "close", None)
        if callable(close):
            close()
        raise IEDBPredictionError(f"IEDB {endpoint} request failed.") from None

    text = _read_limited_text_response(response, endpoint=endpoint).strip()
    if not text:
        raise IEDBPredictionError(f"IEDB {endpoint} returned an empty response.")
    if "\t" not in text.partition("\n")[0]:
        raise IEDBPredictionError(f"IEDB {endpoint} returned an unexpected response format.")
    return text


def _read_limited_text_response(response, *, endpoint: str) -> str:
    try:
        headers = getattr(response, "headers", {})
        content_length = headers.get("Content-Length") if hasattr(headers, "get") else None
        if content_length is not None:
            try:
                announced = int(content_length)
            except (TypeError, ValueError):
                raise IEDBPredictionError(f"IEDB {endpoint} returned an invalid response length.") from None
            if announced < 0 or announced > MAX_IEDB_RESPONSE_BYTES:
                raise IEDBPredictionError(f"IEDB {endpoint} response exceeded the permitted size.")

        iterator = getattr(response, "iter_content", None)
        if callable(iterator):
            chunks: list[bytes] = []
            total = 0
            for chunk in iterator(chunk_size=64 * 1024):
                if not isinstance(chunk, bytes):
                    raise IEDBPredictionError(f"IEDB {endpoint} returned an invalid response body.")
                total += len(chunk)
                if total > MAX_IEDB_RESPONSE_BYTES:
                    raise IEDBPredictionError(f"IEDB {endpoint} response exceeded the permitted size.")
                chunks.append(chunk)
            encoding = getattr(response, "encoding", None) or "utf-8"
            try:
                return b"".join(chunks).decode(encoding, errors="strict")
            except (LookupError, UnicodeDecodeError):
                raise IEDBPredictionError(f"IEDB {endpoint} returned invalid text data.") from None

        text = getattr(response, "text", None)
        if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_IEDB_RESPONSE_BYTES:
            raise IEDBPredictionError(f"IEDB {endpoint} response exceeded the permitted size.")
        return text
    except requests.RequestException:
        raise IEDBPredictionError(f"IEDB {endpoint} response download failed.") from None
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            close()


def _read_tsv(text: str) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text.strip()), delimiter="\t")
    rows = list(reader)
    if not reader.fieldnames or not rows:
        raise IEDBPredictionError("IEDB returned no prediction rows.")
    return rows


def _require_columns(rows: list[dict[str, str]], required: set[str]) -> None:
    columns = set(rows[0])
    missing = sorted(required - columns)
    if missing:
        raise IEDBPredictionError(
            f"IEDB response is missing expected columns: {', '.join(missing)}"
        )


def _required_float(row: dict[str, str], key: str) -> float:
    try:
        value = float(row[key])
    except (KeyError, TypeError, ValueError) as exc:
        raise IEDBPredictionError(f"IEDB returned an invalid {key} value.") from exc
    if not math.isfinite(value):
        raise IEDBPredictionError(f"IEDB returned an invalid {key} value.")
    return value


def _optional_float(value: str | None) -> float | None:
    if value is None or not value.strip():
        return None
    try:
        parsed = float(value)
    except ValueError as exc:
        raise IEDBPredictionError("IEDB returned an invalid numeric prediction value.") from exc
    if not math.isfinite(parsed):
        raise IEDBPredictionError("IEDB returned an invalid numeric prediction value.")
    return parsed


def _required_int(row: dict[str, str], key: str) -> int:
    try:
        return int(row[key])
    except (KeyError, TypeError, ValueError) as exc:
        raise IEDBPredictionError(f"IEDB returned an invalid {key} value.") from exc


def _validate_prediction_coordinates(prediction: dict) -> None:
    start, end = prediction["start"], prediction["end"]
    peptide = prediction["peptide"]
    if (
        prediction["sequenceNumber"] != 1
        or start < 1
        or end < start
        or prediction["length"] != end - start + 1
        or len(peptide) != prediction["length"]
        or not peptide
        or set(peptide) - VALID_AMINO_ACIDS
        or not prediction["allele"]
    ):
        raise IEDBPredictionError("IEDB returned inconsistent peptide coordinates or sequence data.")


def _validate_predictions_against_sequence(
    predictions: list[dict],
    *,
    sequence: str,
    alleles: list[str],
    peptide_length: int,
) -> None:
    allowed_alleles = set(alleles)
    for item in predictions:
        if (
            item["allele"] not in allowed_alleles
            or item["length"] != peptide_length
            or item["end"] > len(sequence)
            or sequence[item["start"] - 1 : item["end"]] != item["peptide"]
        ):
            raise IEDBPredictionError("IEDB prediction did not match the submitted sequence and parameters.")


def _build_bcell_region(residues: list[dict]) -> dict:
    scores = [item["score"] for item in residues]
    return {
        "start": residues[0]["position"],
        "end": residues[-1]["position"],
        "length": len(residues),
        "sequence": "".join(item["residue"] for item in residues),
        "meanScore": round(sum(scores) / len(scores), 4),
        "maxScore": max(scores),
    }
