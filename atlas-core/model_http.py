"""Bounded, single-attempt HTTP transport. No redirects or response-body logging."""
from dataclasses import dataclass
import json
import math
import threading
import time
import urllib.error
import urllib.request

from model_contract import InferenceError, InferenceCancelled, InferenceUnavailable

MAX_BYTES = 2 * 1024 * 1024


class ProviderFailure(InferenceError):
    """Only known categories can supply public messages."""
    def __init__(self, category):
        self.category = category
        self.message = {
            'authentication': 'Model authentication failed.',
            'rate_limit': 'Model rate limit reached.',
            'deadline': 'Model inference deadline exceeded.',
            'redirect': 'Model endpoint redirect refused.',
            'size': 'Model response or input exceeds the size limit.',
            'output': 'Model returned unsupported or malformed output.',
            'transport': 'Model connection failed.',
        }.get(category, 'Model inference failed.')
        super().__init__()


def check_request(request):
    if request.cancel.is_set():
        raise InferenceCancelled()
    if not math.isfinite(request.deadline) or request.deadline <= time.monotonic():
        raise ProviderFailure('deadline')


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HttpTransport:
    def __init__(self, opener=None):
        self.opener = opener or urllib.request.build_opener(_NoRedirect())
        # Cancelled blocking sockets may finish later; bound their resource use.
        self._slots = threading.BoundedSemaphore(4)

    def post(self, request, url, headers, payload):
        check_request(request)
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode('utf-8')
        if len(data) > MAX_BYTES:
            raise ProviderFailure('size')
        if not self._slots.acquire(blocking=False):
            raise InferenceUnavailable()
        done = threading.Event()
        result = []
        def send():
            try:
                wire = urllib.request.Request(url, data=data, headers=headers, method='POST')
                try:
                    check_request(request)
                    response = self.opener.open(wire, timeout=max(.001, request.deadline-time.monotonic()))
                except urllib.error.HTTPError as error:
                    # Never read sensitive error bodies. HTTPError owns the socket.
                    code = error.code
                    error.close()
                    result.append(HttpResponse(code, b''))
                    return
                with response:
                    if response.geturl() != url:
                        result.append(ProviderFailure('redirect'))
                        return
                    chunks = []; size = 0
                    while True:
                        check_request(request)
                        chunk = response.read(min(65536, MAX_BYTES+1-size))
                        if not chunk:
                            break
                        chunks.append(chunk); size += len(chunk)
                        if size > MAX_BYTES:
                            raise ProviderFailure('size')
                    result.append(HttpResponse(response.status, b''.join(chunks)))
            except InferenceError as error:
                result.append(error)
            except Exception:
                result.append(ProviderFailure('transport'))
            finally:
                self._slots.release()
                done.set()
        threading.Thread(target=send, daemon=True, name='atlas-model-http').start()
        while not done.wait(min(.025, max(.001,request.deadline-time.monotonic()))):
            check_request(request)
        check_request(request)
        if isinstance(result[0], InferenceError):
            raise result[0] from None
        return result[0]
