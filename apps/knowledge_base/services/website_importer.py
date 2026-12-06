"""
Website Knowledge Importer for SocialReach AI Knowledge Base.
Crawls and extracts clean text from public web pages with strict SSRF protection,
hop-by-hop redirect validation, DNS resolution checks, IPv4/IPv6 filtering,
and safe HTML content sanitization.
"""
from __future__ import annotations

import ipaddress
import logging
import socket
import urllib.parse
from typing import Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)


class WebsiteImportError(Exception):
    """Raised when website crawling, validation, or sanitization fails."""
    pass


class WebsiteImporter:
    """Safely fetches and extracts text from external websites with strict SSRF defenses."""

    MAX_RESPONSE_BYTES = 5 * 1024 * 1024  # 5 MB
    CONNECT_TIMEOUT_SECONDS = 5
    READ_TIMEOUT_SECONDS = 10
    MAX_REDIRECTS = 3
    USER_AGENT = "SocialReachAI-Bot/1.0 (+https://socialreach.ai; knowledge-ingest)"

    # Cloud metadata endpoints & internal hostnames explicitly blocked
    BLOCKED_HOSTNAMES = {
        'localhost',
        'localhost.localdomain',
        'ip6-localhost',
        'ip6-loopback',
        'metadata.google.internal',
        'metadata.internal',
        '169.254.169.254',
        'instance-data',
        'ecs-metadata',
    }

    # Additional IP networks to block (e.g., Carrier-Grade NAT 100.64.0.0/10)
    BLOCKED_NETWORKS = [
        ipaddress.ip_network('100.64.0.0/10'),
        ipaddress.ip_network('198.18.0.0/15'),
        ipaddress.ip_network('192.0.0.0/24'),
    ]

    @classmethod
    def _is_ip_blocked(cls, ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
        """
        Determines if an IPv4 or IPv6 address is private, loopback, link-local,
        multicast, reserved, or internal cloud metadata.
        """
        # Handle IPv4-mapped IPv6 addresses (e.g., ::ffff:127.0.0.1 or ::ffff:192.168.1.1)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            return cls._is_ip_blocked(ip.ipv4_mapped)

        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_reserved
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_unspecified
        ):
            return True

        # Check special reserved networks
        for net in cls.BLOCKED_NETWORKS:
            if ip in net:
                return True

        return False

    @classmethod
    def validate_url_safety(cls, url: str) -> str:
        """
        Validates URL against SSRF attacks.
        Checks scheme (http/https only), hostname, and resolves all DNS records
        to verify that every resolved IP is a public routable address.
        """
        if not url or not isinstance(url, str):
            raise WebsiteImportError("A valid URL is required.")

        clean_url = url.strip()
        parsed = urllib.parse.urlparse(clean_url)

        # 1. Scheme restriction: HTTP and HTTPS only
        scheme = parsed.scheme.lower()
        if scheme not in ('http', 'https'):
            raise WebsiteImportError(f"Protocol '{scheme}' is forbidden. Only HTTP and HTTPS URLs are allowed.")

        # 2. Hostname extraction
        hostname = parsed.hostname
        if not hostname:
            raise WebsiteImportError("Invalid URL: Hostname is missing.")

        hostname_lower = hostname.lower()
        if hostname_lower in cls.BLOCKED_HOSTNAMES:
            raise WebsiteImportError(f"Access to '{hostname}' is blocked for security reasons.")

        # 3. Direct IP address check (if hostname is an IP string)
        try:
            direct_ip = ipaddress.ip_address(hostname_lower)
            if cls._is_ip_blocked(direct_ip):
                raise WebsiteImportError(
                    f"Direct access to private/internal IP '{direct_ip}' is forbidden (SSRF defense)."
                )
        except ValueError:
            # Not an IP literal, it is a domain name
            pass

        # 4. DNS resolution validation
        try:
            addr_info = socket.getaddrinfo(hostname, None)
        except socket.gaierror as exc:
            raise WebsiteImportError(f"Could not resolve hostname '{hostname}': {exc}")

        if not addr_info:
            raise WebsiteImportError(f"Hostname '{hostname}' did not resolve to any IP address.")

        for item in addr_info:
            ip_str = item[4][0]
            try:
                ip = ipaddress.ip_address(ip_str)
            except ValueError:
                continue

            if cls._is_ip_blocked(ip):
                raise WebsiteImportError(
                    f"Access to private/internal IP address '{ip_str}' (resolved from '{hostname}') is forbidden."
                )

        return parsed.geturl()

    @classmethod
    def fetch_and_clean(cls, url: str) -> Dict[str, str]:
        """
        Fetches web page content with hop-by-hop redirect SSRF validation,
        size limits, and returns sanitized text and metadata.
        Returns: {'title': str, 'description': str, 'text': str, 'url': str}
        """
        current_url = url.strip()
        session = requests.Session()

        headers = {
            'User-Agent': cls.USER_AGENT,
            'Accept': 'text/html,application/xhtml+xml',
        }

        response = None
        for hop in range(cls.MAX_REDIRECTS + 1):
            # 1. Validate safety of the current URL (at every hop)
            validated_url = cls.validate_url_safety(current_url)

            try:
                response = session.get(
                    validated_url,
                    headers=headers,
                    timeout=(cls.CONNECT_TIMEOUT_SECONDS, cls.READ_TIMEOUT_SECONDS),
                    stream=True,
                    allow_redirects=False,
                )
            except requests.RequestException as exc:
                raise WebsiteImportError(f"Failed to fetch website at '{validated_url}': {exc}")

            # 2. Check for redirect
            if response.is_redirect or response.status_code in (301, 302, 303, 307, 308):
                if hop >= cls.MAX_REDIRECTS:
                    raise WebsiteImportError(
                        f"Redirect chain exceeded maximum allowed hops ({cls.MAX_REDIRECTS})."
                    )
                location = response.headers.get('Location')
                if not location:
                    raise WebsiteImportError("Redirect response missing Location header.")
                # Resolve relative redirects safely
                current_url = urllib.parse.urljoin(validated_url, location)
                continue
            else:
                # Terminal response reached
                break

        if not response:
            raise WebsiteImportError("Failed to receive a response from target URL.")

        try:
            response.raise_for_status()

            # 3. Content-Type validation
            content_type = response.headers.get('Content-Type', '').lower()
            if 'text/html' not in content_type and 'xhtml' not in content_type:
                raise WebsiteImportError(
                    f"URL returned non-HTML content type '{content_type}'. Only HTML pages can be indexed."
                )

            # 4. Stream and enforce maximum byte limit (decompression bomb protection)
            content_bytes = bytearray()
            for chunk in response.iter_content(chunk_size=8192):
                content_bytes.extend(chunk)
                if len(content_bytes) > cls.MAX_RESPONSE_BYTES:
                    raise WebsiteImportError(
                        f"Web page size exceeds maximum limit of {cls.MAX_RESPONSE_BYTES // (1024 * 1024)} MB."
                    )

            html_text = content_bytes.decode(response.encoding or 'utf-8', errors='replace')

        except requests.HTTPError as exc:
            raise WebsiteImportError(f"HTTP error {response.status_code} fetching page: {exc}")
        finally:
            if response:
                response.close()
            session.close()

        return cls.parse_html(html_text, validated_url)

    @classmethod
    def parse_html(cls, html_content: str, source_url: str = "") -> Dict[str, str]:
        """Parses HTML, removes boilerplate and active elements, and extracts structured text."""
        soup = BeautifulSoup(html_content, 'html.parser')

        # Remove unwanted boilerplate, active scripting, and UI navigation elements
        for element in soup([
            'script', 'style', 'noscript', 'header', 'footer',
            'nav', 'aside', 'form', 'iframe', 'button', 'svg', 'canvas',
            'object', 'embed', 'applet'
        ]):
            element.decompose()

        # Extract title
        title = ""
        if soup.title and soup.title.string:
            title = soup.title.string.strip()
        elif soup.h1:
            title = soup.h1.get_text().strip()

        # Extract meta description
        meta_desc = ""
        desc_tag = soup.find('meta', attrs={'name': 'description'}) or soup.find('meta', attrs={'property': 'og:description'})
        if desc_tag and desc_tag.get('content'):
            meta_desc = desc_tag['content'].strip()

        # Extract structured content blocks
        text_lines = []
        for p in soup.find_all(['p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'li', 'td', 'th']):
            line = p.get_text().strip()
            if line and len(line) > 10:  # Skip trivial snippets
                text_lines.append(line)

        clean_text = "\n\n".join(text_lines)
        if not clean_text:
            body = soup.find('body')
            clean_text = body.get_text(separator='\n\n', strip=True) if body else ""

        if not clean_text or len(clean_text) < 20:
            raise WebsiteImportError("Web page did not contain sufficient readable text.")

        return {
            'title': title or "Website Page",
            'description': meta_desc,
            'text': clean_text,
            'url': source_url,
        }
