"""The CA bundle boto3 verifies the S3 and SNS endpoints against.

botocore uses certifi's bundle whenever certifi is installed, and the tests mock AWS with moto, so no other test
sees which roots that bundle holds.
"""

import ssl

import certifi
from botocore.httpsession import get_cert_path


def _ca_common_names(cafile: str) -> set[str]:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=cafile)
    return {
        value for cert in context.get_ca_certs() for rdn in cert["subject"] for key, value in rdn if key == "commonName"
    }


def test_boto3_verifies_against_certifi_bundle():
    assert get_cert_path(True) == certifi.where()


def test_bundle_trusts_the_roots_aws_endpoints_chain_to():
    names = _ca_common_names(certifi.where())
    assert {"Amazon Root CA 1", "Starfield Services Root Certificate Authority - G2"} <= names


def test_bundle_drops_the_compromised_emsign_root():
    # GHSA-6q48-6c7w-9gw2: intermediates under this root have compromised keys.
    assert "emSign ECC Root CA - G3" not in _ca_common_names(certifi.where())
