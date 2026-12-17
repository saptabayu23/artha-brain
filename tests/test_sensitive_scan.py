import pytest

from artha_brain.ingestion.sensitive_scan import scan


@pytest.mark.parametrize("text,category", [
    ("db password: S3cr3t!pass", "password"),
    ("Kata sandi = rahasia123", "password"),
    ("jdbc url oracle://appuser:Tiger123@10.0.0.5:1521/ORCL", "url_credentials"),
    ("api_key = 'abcd1234efgh5678'", "secret_assignment"),
    ("key AKIAIOSFODNN7EXAMPLE", "cloud_key"),
    ("-----BEGIN RSA PRIVATE KEY-----", "private_key"),
    ("Nilai kontrak Rp 1.250.000.000", "money"),
    ("budget USD 12,500", "money"),
    ("biaya 3 miliar", "money"),
])
def test_block_categories(text, category):
    result = scan(text)
    assert result.blocked
    assert category in result.summary()


@pytest.mark.parametrize("text", [
    "password: ********",
    "Password: <see vault>",
    "reset the password via the portal",
    "Kafka 3.9.1 and Talend 8.0",
    "progress 65 percent, 120 jobs migrated",
])
def test_no_false_block(text):
    assert not scan(text).blocked


def test_redaction_and_masking():
    text = "Contact budi.santoso@example.co.id or 0812-3456-7890, server 192.168.10.25"
    result = scan(text)
    assert not result.blocked
    assert result.text == "Contact [EMAIL] or [PHONE], server [IP]"
    assert set(result.summary()) == {"email", "phone", "ipv4"}
    for f in result.findings:            # the report never repeats the full value
        assert "budi.santoso@example.co.id" not in f.context
        assert "192.168.10.25" not in f.context


def test_policy_override():
    assert not scan("Rp 1.000.000", {"money": "redact"}).blocked
    assert scan("Rp 1.000.000", {"money": "ignore"}).findings == []
