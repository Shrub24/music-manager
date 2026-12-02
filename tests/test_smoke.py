from music_manager.cli import app


def test_cli_app_exists() -> None:
    assert app is not None
