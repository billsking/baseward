"""Client-supplied request ids must not suppress unauthenticated audit rows."""

from app.audit.service import AUDIT_REQUEST_ID_MAX_LEN, AuditService, _audit_request_id


class _SessionContext:
    def __init__(self, factory) -> None:
        self._factory = factory

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc) -> bool:
        return False

    def add(self, row) -> None:
        self._factory.pending = row

    async def commit(self) -> None:
        self._factory.calls += 1
        if self._factory.fail_first and self._factory.calls == 1:
            raise RuntimeError("duplicate request_id")
        self._factory.committed.append(self._factory.pending)


class _Factory:
    def __init__(self, fail_first: bool = False) -> None:
        self.fail_first = fail_first
        self.calls = 0
        self.pending = None
        self.committed = []

    def __call__(self):
        return _SessionContext(self)


def test_oversized_request_id_is_replaced():
    assert _audit_request_id("a" * AUDIT_REQUEST_ID_MAX_LEN) == "a" * AUDIT_REQUEST_ID_MAX_LEN
    assert len(_audit_request_id("a" * (AUDIT_REQUEST_ID_MAX_LEN + 1))) == 36


async def test_valid_request_id_is_used_as_is():
    factory = _Factory()
    await AuditService(factory).record_admin_login("req-123", "admin", "127.0.0.1", False)
    assert factory.calls == 1
    assert factory.committed[0].request_id == "req-123"


async def test_rejected_request_id_falls_back_to_server_id():
    factory = _Factory(fail_first=True)
    await AuditService(factory).record_admin_login("a" * 64, "admin", "127.0.0.1", False)
    assert factory.calls == 2
    assert len(factory.committed) == 1
    assert len(factory.committed[0].request_id) == AUDIT_REQUEST_ID_MAX_LEN