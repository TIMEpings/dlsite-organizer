from dlsite_organizer import __version__, application_user_agent
from dlsite_organizer.services.update_checker import SemVer


def test_application_version_matches_release_tag_and_http_identity() -> None:
    release = SemVer.parse(f"v{__version__}")
    assert SemVer.parse(__version__) == release
    assert application_user_agent() == f"dlsite-organizer/{__version__}"
