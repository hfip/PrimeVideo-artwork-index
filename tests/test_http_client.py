from primevideo_index.http_client import HttpClient, HttpError


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200):
        self._body = body
        self.status = status
        self.headers = {}

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_get_text_retries_server_error_then_succeeds():
    bodies = [FakeResponse(b"nope", status=503), FakeResponse(b"<html>ok</html>", status=200)]
    calls = {"n": 0}

    def opener(request, timeout=None):
        index = min(calls["n"], len(bodies) - 1)
        calls["n"] += 1
        return bodies[index]

    client = HttpClient(max_retries=3, pause=0, opener=opener, sleeper=lambda _delay: None)
    text = client.get_text("https://example.test/page")
    assert "ok" in text
    assert calls["n"] == 2
