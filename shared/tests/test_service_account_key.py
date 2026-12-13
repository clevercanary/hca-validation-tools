"""init_apis loads the service account's PEM key and signs with it, through google-auth and cryptography.

The other entry-sheet tests patch `Credentials.from_service_account_info`, so none of them parses a
real key. These use a freshly generated RSA key and patch only the network-facing gspread and Drive
clients.
"""

import json
from unittest.mock import MagicMock, patch

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from hca_validation.entry_sheet_validator.validate_sheet import SheetReadError, init_apis


def _service_account_json(private_key_pem: str) -> str:
    return json.dumps(
        {
            "type": "service_account",
            "project_id": "test-project",
            "private_key_id": "test-key-id",
            "private_key": private_key_pem,
            "client_email": "test@test-project.iam.gserviceaccount.com",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    )


@pytest.fixture
def no_lambda_env(monkeypatch):
    # Outside Lambda, init_apis reads GOOGLE_SERVICE_ACCOUNT instead of the secrets extension.
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)


@patch("googleapiclient.discovery.build")
@patch("gspread.authorize")
def test_init_apis_signs_with_the_service_account_key(mock_authorize, mock_build, monkeypatch, no_lambda_env):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT", _service_account_json(pem))
    mock_authorize.return_value = MagicMock()
    mock_build.return_value = MagicMock()

    init_apis()

    credentials = mock_build.call_args.kwargs["credentials"]
    signature = credentials.sign_bytes(b"payload")
    # Raises InvalidSignature if google-auth's cryptography signer produced the wrong bytes.
    key.public_key().verify(signature, b"payload", padding.PKCS1v15(), hashes.SHA256())


@patch("googleapiclient.discovery.build")
@patch("gspread.authorize")
def test_init_apis_rejects_a_malformed_key(mock_authorize, mock_build, monkeypatch, no_lambda_env):
    pem = "-----BEGIN PRIVATE KEY-----\nbm90IGEga2V5\n-----END PRIVATE KEY-----\n"
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT", _service_account_json(pem))

    with pytest.raises(SheetReadError) as excinfo:
        init_apis()

    assert excinfo.value.error_code == "auth_error"
    mock_authorize.assert_not_called()
