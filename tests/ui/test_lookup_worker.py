from tests.services.test_lookup import FakeProvider

from dlsite_organizer.providers.dlsite.exceptions import DlsiteConnectionError
from dlsite_organizer.services.cover import CoverService
from dlsite_organizer.services.lookup import LookupService
from dlsite_organizer.services.naming import NamingService
from dlsite_organizer.ui.workers.lookup_worker import LookupWorker


def test_worker_emits_user_safe_service_failure() -> None:
    service = LookupService(
        FakeProvider(failure=DlsiteConnectionError("internal details")),
        NamingService(),
    )
    worker = LookupWorker(service, CoverService(), "RJ01609020")
    messages: list[str] = []
    completions: list[bool] = []
    worker.failed.connect(messages.append)
    worker.finished.connect(lambda: completions.append(True))

    worker.run()

    assert messages == ["连接 DLsite 失败，请检查网络后稍后重试。"]
    assert completions == [True]
    assert "internal details" not in messages[0]


def test_optional_cover_error_keeps_metadata_and_translation_flow(monkeypatch):
    from dlsite_organizer.domain.work import Work

    work = Work(workno="RJ000001", title="晨光", cover_url="https://example.test/cover.jpg")
    service = LookupService(FakeProvider(work), NamingService())
    covers = CoverService()

    def unavailable(workno, url):
        raise RuntimeError("image transport unavailable")

    monkeypatch.setattr(covers, "fetch_for_work", unavailable)
    worker = LookupWorker(service, covers, work.workno)
    events = []
    worker.result_ready.connect(lambda result: events.append(result.work))
    worker.cover_ready.connect(lambda code, data: events.append((code, data)))
    worker.translations_finished.connect(lambda: events.append("translations"))
    worker.failed.connect(events.append)
    worker.finished.connect(lambda: events.append("finished"))
    worker.run()

    assert events == [work, (work.workno, b""), "translations", "finished"]
