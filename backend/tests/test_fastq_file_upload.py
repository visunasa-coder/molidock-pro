import asyncio
import gzip
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile

from app.routers.chemistry import analyze_fastq_file_quality_route
from app.services.bioinformatics import MAX_FASTQ_BYTES


SAMPLE = b"@read1\nACGT\n+read1\nIIII\n"
USER = SimpleNamespace(id=7)


def test_plain_fastq_file_qc_is_bounded_and_not_retained():
    upload = UploadFile(filename="reads.fastq", file=BytesIO(SAMPLE))
    result = asyncio.run(analyze_fastq_file_quality_route(upload, USER))
    assert result["record_count"] == 1
    assert result["base_count"] == 4
    assert result["input"] == {"filename": "reads.fastq", "compressed_gzip": False, "retained": False}
    assert upload.file.closed


def test_gzip_fastq_file_is_expanded_within_limit():
    upload = UploadFile(filename="reads.fq.gz", file=BytesIO(gzip.compress(SAMPLE)))
    result = asyncio.run(analyze_fastq_file_quality_route(upload, USER))
    assert result["record_count"] == 1
    assert result["input"]["compressed_gzip"] is True


def test_fastq_gzip_bomb_is_rejected_by_expanded_size_limit():
    payload = gzip.compress(b"A" * (MAX_FASTQ_BYTES + 1))
    upload = UploadFile(filename="oversized.fastq.gz", file=BytesIO(payload))
    with pytest.raises(HTTPException) as error:
        asyncio.run(analyze_fastq_file_quality_route(upload, USER))
    assert error.value.status_code == 413
    assert upload.file.closed


@pytest.mark.parametrize(("filename", "payload"), [
    ("reads.txt", SAMPLE),
    ("reads.fastq.gz", b"not gzip"),
    ("reads.fastq", b"\xff\xfe"),
])
def test_fastq_file_qc_rejects_invalid_file_type_compression_and_encoding(filename, payload):
    upload = UploadFile(filename=filename, file=BytesIO(payload))
    with pytest.raises(HTTPException) as error:
        asyncio.run(analyze_fastq_file_quality_route(upload, USER))
    assert error.value.status_code in {415, 422}
    assert upload.file.closed
