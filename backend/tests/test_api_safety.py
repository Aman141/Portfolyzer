import pytest


@pytest.mark.parametrize("host", ["localhost", "localhost:8000", "127.0.0.1", "127.0.0.1:5173"])
def test_local_hosts_are_served(client, host):
    assert client.get("/api/health", headers={"host": host}).status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8000", "192.168.1.20:8000", "localhost.evil.example"])
def test_foreign_host_is_refused_dns_rebinding(client, host):
    # A page that rebinds its own domain to 127.0.0.1 still sends its own Host header.
    response = client.get("/api/portfolio", headers={"host": host})
    assert response.status_code == 400


def test_cross_origin_write_is_refused(client):
    response = client.post("/api/health", headers={"origin": "https://evil.example", "x-portfolyzer": "1"})
    assert response.status_code == 403
    assert "Cross-origin" in response.json()["detail"]


def test_write_without_custom_header_is_refused(client):
    # e.g. a plain HTML form posting from another site (no custom headers possible without CORS).
    response = client.post("/api/health", headers={"origin": "http://localhost:5173"})
    assert response.status_code == 403
    assert "X-Portfolyzer" in response.json()["detail"]


@pytest.mark.parametrize("origin", [None, "http://localhost:5173", "http://127.0.0.1:8000"])
def test_local_write_passes_the_guard(client, origin):
    headers = {"x-portfolyzer": "1"} | ({"origin": origin} if origin else {})
    # Passes the guard and reaches routing; /api/health has no POST route, hence 405.
    assert client.post("/api/health", headers=headers).status_code == 405


def test_reads_need_no_header(client):
    assert client.get("/api/health", headers={"origin": "http://localhost:5173"}).status_code == 200
