"""Company research by scraping the lead's website directly (free, no API keys).

Safety: the URL comes from an untrusted form, so every request (and every redirect)
is checked to point at a public IP address. This blocks SSRF into localhost / LAN /
cloud metadata endpoints.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

FREE_EMAIL_DOMAINS = {
    "gmail.com", "googlemail.com", "yahoo.com", "ymail.com", "hotmail.com", "outlook.com",
    "live.com", "msn.com", "icloud.com", "me.com", "mac.com", "aol.com", "proton.me",
    "protonmail.com", "gmx.com", "gmx.net", "mail.com", "zoho.com", "yandex.com", "yandex.ru",
    "qq.com", "163.com", "rediffmail.com",
}

USER_AGENT = "Mozilla/5.0 (compatible; LeadResearchBot/1.0)"
MAX_BYTES = 1_500_000
MAX_TEXT_CHARS = 6000
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
MAX_REDIRECTS = 4
EXTRA_PATHS = ("/about", "/about-us", "/services")


class UnsafeURLError(ValueError):
    pass


def email_domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].lower()


def is_free_email(email: str) -> bool:
    return email_domain(email) in FREE_EMAIL_DOMAINS


def normalize_url(raw: str | None) -> str | None:
    if not raw:
        return None
    raw = raw.strip()
    if re.match(r"^[a-z][a-z0-9+.-]*:(?!\d)", raw, re.I) and not re.match(r"^https?://", raw, re.I):
        return None  # some other scheme, e.g. javascript: or ftp:
    if not re.match(r"^https?://", raw, re.I):
        raw = "https://" + raw
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or "." not in parsed.hostname:
        return None
    return f"{parsed.scheme}://{parsed.hostname}{parsed.path or '/'}"


def guess_website(website: str | None, email: str) -> str | None:
    """Use the website from the form, else the email's domain if it's a business email."""
    url = normalize_url(website)
    if url:
        return url
    if not is_free_email(email):
        return f"https://{email_domain(email)}/"
    return None


async def _assert_public_host(host: str) -> None:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise UnsafeURLError(f"cannot resolve {host}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global or ip.is_multicast:
            raise UnsafeURLError(f"{host} resolves to non-public address {ip}")


async def safe_get(client: httpx.AsyncClient, url: str) -> httpx.Response:
    """GET with manual redirects, a public-IP check on every hop and a body size cap."""
    for _ in range(MAX_REDIRECTS + 1):
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise UnsafeURLError(f"bad url {url}")
        if parsed.port not in (None, 80, 443):
            raise UnsafeURLError("non-standard port")
        await _assert_public_host(parsed.hostname)
        async with client.stream("GET", url) as resp:
            if resp.is_redirect and "location" in resp.headers:
                url = urljoin(url, resp.headers["location"])
                continue
            body = bytearray()
            async for chunk in resp.aiter_bytes():
                body.extend(chunk)
                if len(body) > MAX_BYTES:
                    break
            # aiter_bytes() already decompressed the body, so drop the encoding headers.
            headers = {k: v for k, v in resp.headers.items()
                       if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")}
            return httpx.Response(resp.status_code, headers=headers, content=bytes(body),
                                  request=resp.request)
    raise UnsafeURLError("too many redirects")


def extract_page(html: str, base_url: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "iframe", "form"]):
        tag.decompose()

    def meta(name: str) -> str | None:
        el = soup.find("meta", attrs={"name": name}) or soup.find("meta", attrs={"property": name})
        if el is None:
            return None
        return (el.get("content") or "").strip() or None

    socials = set()
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if any(s in href for s in ("linkedin.com/company", "linkedin.com/in", "twitter.com",
                                   "x.com/", "facebook.com", "instagram.com")):
            socials.add(href.split("?")[0])

    headings = [h.get_text(" ", strip=True) for h in soup.find_all(["h1", "h2"])][:15]
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    return {
        "url": base_url,
        "title": soup.title.get_text(strip=True) if soup.title else None,
        "description": meta("description") or meta("og:description"),
        "site_name": meta("og:site_name"),
        "headings": [h for h in headings if h],
        "social_links": sorted(socials)[:10],
        "text": text[:MAX_TEXT_CHARS],
    }


async def enrich(website: str | None, email: str) -> dict:
    """Return a dict of company research. Never raises: failures are recorded in the result."""
    result: dict = {
        "email_domain": email_domain(email),
        "free_email": is_free_email(email),
        "website": None,
        "pages": [],
        "errors": [],
    }
    url = guess_website(website, email)
    if not url:
        result["errors"].append("no website and personal email address")
        return result
    result["website"] = url

    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False,
                                 headers={"User-Agent": USER_AGENT}) as client:
        try:
            resp = await safe_get(client, url)
            if resp.status_code >= 400:
                result["errors"].append(f"homepage HTTP {resp.status_code}")
                return result
            if "html" not in resp.headers.get("content-type", "html"):
                result["errors"].append("homepage is not HTML")
                return result
            result["pages"].append(extract_page(resp.text, str(resp.request.url)))
        except (httpx.HTTPError, UnsafeURLError) as e:
            result["errors"].append(f"homepage: {e.__class__.__name__}: {e}")
            return result

        # Try one secondary page for more context (first that works).
        root = f"{urlparse(url).scheme}://{urlparse(url).hostname}"
        for path in EXTRA_PATHS:
            try:
                resp = await safe_get(client, root + path)
                if resp.status_code < 400 and "html" in resp.headers.get("content-type", ""):
                    page = extract_page(resp.text, root + path)
                    page["text"] = page["text"][:3000]
                    result["pages"].append(page)
                    break
            except (httpx.HTTPError, UnsafeURLError):
                continue
    return result
