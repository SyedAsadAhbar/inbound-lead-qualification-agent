import pytest

from app import enrichment as e


def test_guess_website():
    assert e.guess_website("acme.io", "a@gmail.com") == "https://acme.io/"
    assert e.guess_website(None, "a@acme.io") == "https://acme.io/"
    assert e.guess_website(None, "a@gmail.com") is None
    assert e.guess_website("javascript:alert(1)", "a@gmail.com") is None


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "10.0.0.5", "169.254.169.254", "192.168.1.1"])
async def test_private_hosts_blocked(host):
    with pytest.raises(e.UnsafeURLError):
        await e._assert_public_host(host)


async def test_enrich_never_raises_on_blocked_url():
    out = await e.enrich("http://127.0.0.1:8000/", "x@gmail.com")
    assert out["pages"] == [] and out["errors"]


def test_extract_page():
    html = """<html><head><title>Acme | Automation</title>
      <meta name="description" content="We build robots"></head>
      <body><script>evil()</script><h1>Hello</h1><p>Some   text</p>
      <a href="https://www.linkedin.com/company/acme?trk=x">in</a></body></html>"""
    p = e.extract_page(html, "https://acme.io/")
    assert p["title"] == "Acme | Automation"
    assert p["description"] == "We build robots"
    assert p["headings"] == ["Hello"]
    assert "evil" not in p["text"] and "Some text" in p["text"]
    assert p["social_links"] == ["https://www.linkedin.com/company/acme"]
