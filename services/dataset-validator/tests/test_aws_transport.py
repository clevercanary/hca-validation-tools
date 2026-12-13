"""The S3 and SNS calls in main.py over botocore's real HTTP transport (urllib3).

moto intercepts each request before botocore hands it to urllib3, so the other tests never send one through urllib3.
These give urllib3 one end of a socket pair in place of a TCP connection, and answer on the other end with an HTTP
handler that replies in chunked transfer encoding. Everything above the socket is real: urllib3 sends each request and
reads each response, through ``HTTPResponse.stream()`` where botocore uses it. A socket pair needs no port, so the test
also runs where binding a local port is not allowed.
"""

import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import ClassVar

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

OBJECT_BODY = b"h5ad bytes " * 1000
SOURCE_SHA256 = "0" * 64
MESSAGE_ID = "11111111-2222-3333-4444-555555555555"
PUBLISH_RESPONSE = (
    '<PublishResponse xmlns="http://sns.amazonaws.com/doc/2010-03-31/">'
    f"<PublishResult><MessageId>{MESSAGE_ID}</MessageId></PublishResult>"
    "<ResponseMetadata><RequestId>req-1</RequestId></ResponseMetadata>"
    "</PublishResponse>"
).encode()


class FakeAws(BaseHTTPRequestHandler):
    """Answers S3 HEAD, GET and PUT and SNS Publish, recording each request's method, path and body."""

    protocol_version = "HTTP/1.1"
    requests: ClassVar[list[tuple[str, str, bytes]]] = []

    def log_message(self, format, *args):
        pass

    def _read_body(self) -> bytes:
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            body = b""
            while True:
                size = int(self.rfile.readline().split(b";")[0], 16)
                if size == 0:
                    while self.rfile.readline() not in (b"\r\n", b"\n", b""):
                        pass
                    return body
                body += self.rfile.read(size)
                self.rfile.readline()
        return self.rfile.read(int(self.headers.get("Content-Length", 0)))

    def _send_chunked(self, status: int, headers: dict[str, str], body: bytes) -> None:
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for start in range(0, len(body), 1024):
            chunk = body[start : start + 1024]
            self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
        self.wfile.write(b"0\r\n\r\n")

    def do_HEAD(self):
        self._read_body()
        FakeAws.requests.append(("HEAD", self.path, b""))
        self.send_response(200)
        self.send_header("Content-Length", str(len(OBJECT_BODY)))
        self.send_header("ETag", '"etag"')
        self.send_header("x-amz-meta-source-sha256", SOURCE_SHA256)
        self.end_headers()

    def do_GET(self):
        self._read_body()
        FakeAws.requests.append(("GET", self.path, b""))
        self._send_chunked(200, {"ETag": '"etag"', "Content-Type": "application/octet-stream"}, OBJECT_BODY)

    def do_PUT(self):
        FakeAws.requests.append(("PUT", self.path, self._read_body()))
        self._send_chunked(200, {"ETag": '"etag"'}, b"")

    def do_POST(self):
        FakeAws.requests.append(("POST", self.path, self._read_body()))
        self._send_chunked(200, {"Content-Type": "text/xml"}, PUBLISH_RESPONSE)


@pytest.fixture
def fake_aws_endpoint(monkeypatch):
    """Point boto3 at a fake endpoint and connect each urllib3 connection to a FakeAws handler thread."""
    import urllib3.util.connection

    FakeAws.requests = []
    server_ends: list[socket.socket] = []

    def connect_to_fake_aws(address, *args, **kwargs):
        client_end, server_end = socket.socketpair()
        server_ends.append(server_end)
        threading.Thread(target=FakeAws, args=(server_end, address, None), daemon=True).start()
        return client_end

    monkeypatch.setattr(urllib3.util.connection, "create_connection", connect_to_fake_aws)
    monkeypatch.setenv("AWS_ENDPOINT_URL", "http://127.0.0.1:8999")
    yield FakeAws.requests
    for server_end in server_ends:
        server_end.close()


def _message():
    from dataset_validator.main import ValidationMessage

    return ValidationMessage(
        file_id="file-1",
        status="success",
        timestamp="2024-01-01T12:00:00Z",
        bucket="test-bucket",
        key="test-network/test-atlas/source-datasets/test.h5ad",
        batch_job_id="job-1",
    )


def test_download_s3_file_over_urllib3(fake_aws_endpoint, tmp_path):
    """download_s3_file's head_object, and download_file's own HEAD and GET, read their responses through urllib3."""
    from dataset_validator.main import download_s3_file

    local_path = tmp_path / "test.h5ad"

    assert download_s3_file("test-bucket", "dir/test.h5ad", local_path) == SOURCE_SHA256
    assert local_path.read_bytes() == OBJECT_BODY
    assert [(method, path) for method, path, _ in fake_aws_endpoint] == [
        ("HEAD", "/test-bucket/dir/test.h5ad"),
        ("HEAD", "/test-bucket/dir/test.h5ad"),
        ("GET", "/test-bucket/dir/test.h5ad"),
    ]


def test_write_validation_results_to_s3_over_urllib3(fake_aws_endpoint):
    """write_validation_results_to_s3 sends the claim check through urllib3."""
    from dataset_validator.main import S3_VALIDATION_METADATA_PREFIX, write_validation_results_to_s3

    message = _message()

    assert write_validation_results_to_s3(message, "results-bucket", "file-1", "job-1") is True
    [(method, path, body)] = fake_aws_endpoint
    assert (method, path) == ("PUT", f"/results-bucket/{S3_VALIDATION_METADATA_PREFIX}/file-1/job-1.json")
    assert message.to_json().encode() in body


def test_publish_validation_result_over_urllib3(fake_aws_endpoint, caplog):
    """publish_validation_result sends the pointer and reads the chunked Publish response through urllib3."""
    from dataset_validator.main import publish_validation_result

    message = _message()
    topic_arn = "arn:aws:sns:us-east-1:123456789012:validation-results"

    with caplog.at_level("INFO", logger="dataset_validator.main"):
        assert publish_validation_result(message, topic_arn) is True
    [(method, _, body)] = fake_aws_endpoint
    assert method == "POST"
    assert b"Action=Publish" in body
    assert MESSAGE_ID in caplog.text
