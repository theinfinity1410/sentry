"""Bounded HTTPS transport for public GitHub and GitLab API endpoints."""
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from .providers import MAX_RESPONSE

class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

class HTTPSProviderTransport:
    def __init__(self, provider, *, timeout=10):
        origins = {"github": "https://api.github.com", "gitlab": "https://gitlab.com/api/v4"}
        if provider not in origins or not 0 < timeout <= 30:
            raise ValueError("invalid provider or timeout")
        self.provider, self.origin, self.timeout = provider, origins[provider], timeout
        self._opener = build_opener(_NoRedirect())

    def request(self, method, path, query, token):
        if method != "GET" or not path.startswith("/") or path.startswith("//"):
            raise ValueError("invalid provider request")
        request = Request(self.origin + path + ("?" + urlencode(query) if query else ""),
                          headers={"Authorization": "Bearer " + token, "Accept": "application/json", "User-Agent": "sentry-repository-connector"}, method="GET")
        try:
            response = self._opener.open(request, timeout=self.timeout)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, dict(response.headers.items()), response.read(MAX_RESPONSE + 1)
