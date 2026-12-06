import asyncio
import math
import struct
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile

from app.routers.chemistry import analyze_sanger_ab1_route
from app.services.bioinformatics import analyze_sanger_ab1


def abif_fixture():
    entries = [
        (b"PBAS", 2, 2, 1, b"ACGT"),
        (b"PCON", 2, 1, 1, bytes([30, 25, 40, 10])),
        (b"PLOC", 2, 5, 4, struct.pack(">4i", 1, 3, 5, 7)),
        (b"FWO_", 1, 2, 1, b"GATC"),
        (b"DATA", 9, 4, 2, struct.pack(">8h", 1, 4, 2, 0, 1, 3, 2, 1)),
        (b"DATA", 10, 4, 2, struct.pack(">8h", 0, 1, 5, 2, 0, 1, 0, 0)),
        (b"DATA", 11, 4, 2, struct.pack(">8h", 1, 1, 0, 2, 6, 2, 1, 0)),
        (b"DATA", 12, 4, 2, struct.pack(">8h", 0, 0, 1, 3, 2, 5, 1, 0)),
    ]
    directory_offset = 30
    payload_offset = directory_offset + len(entries) * 28
    directory = []
    payloads = []
    for tag, number, element_type, element_size, payload in entries:
        size = len(payload)
        element_count = size // element_size
        if size <= 4:
            data_offset = int.from_bytes(payload.ljust(4, b"\x00"), "big")
        else:
            data_offset = payload_offset
            payloads.append(payload)
            payload_offset += size
        directory.append(struct.pack(">4sI2H4I", tag, number, element_type, element_size, element_count, size, data_offset, 0))
    directory_bytes = b"".join(directory)
    root = struct.pack(">H4sI2H3I", 101, b"tdir", 1, 1023, 28, len(entries), len(directory_bytes), directory_offset)
    return b"ABIF" + root + directory_bytes + b"".join(payloads)


def test_abif_extracts_called_bases_qualities_peaks_and_dye_mapped_traces():
    result = analyze_sanger_ab1(abif_fixture())
    assert result["sequence"] == "ACGT"
    assert result["quality_values_phred"] == [30, 25, 40, 10]
    assert result["quality_summary"]["q20_base_percent"] == 75.0
    assert result["peak_locations_zero_based"] == [1, 3, 5, 7]
    assert result["trace"]["dye_channel_order"] == "GATC"
    assert result["trace"]["channels"]["G"][1] == 4
    assert result["trace"]["sample_count"] == 8
    assert "does not run base calling" in result["method"]["limitations"]


def test_sanger_route_processes_upload_without_retaining_file():
    upload = UploadFile(filename="sample.ab1", file=BytesIO(abif_fixture()))
    result = asyncio.run(analyze_sanger_ab1_route(upload, SimpleNamespace(id=7)))
    assert result["input"] == {"filename": "sample.ab1", "retained": False}
    assert upload.file.closed


@pytest.mark.parametrize("raw", [b"", b"not an AB1 file", b"ABIF" + b"\x00" * 30])
def test_abif_rejects_empty_wrong_magic_or_truncated_header(raw):
    with pytest.raises(ValueError):
        analyze_sanger_ab1(raw)


def test_sanger_route_rejects_wrong_extension():
    upload = UploadFile(filename="sample.txt", file=BytesIO(abif_fixture()))
    with pytest.raises(HTTPException) as error:
        asyncio.run(analyze_sanger_ab1_route(upload, SimpleNamespace(id=7)))
    assert error.value.status_code == 415
    assert upload.file.closed
