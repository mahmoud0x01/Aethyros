"""The packaged app's launcher (aethyros.desktop). The full start-up path is exercised by
packages/desktop-native/Scripts/fresh-state-check.sh against a packaged bundle."""

from aethyros import desktop


def test_refuses_a_data_folder_with_spaces(monkeypatch, tmp_path, capsys):
    # pgserver hands the socket folder to pg_ctl unquoted, so a path with a space would fail later and obscurely.
    monkeypatch.setenv("AETHYROS_DATA", str(tmp_path / "Application Support" / "Aethyros"))
    monkeypatch.setenv("AETHYROS_PORT", "1")
    assert desktop.main() == 2
    assert "must not contain spaces" in capsys.readouterr().err
    assert not (tmp_path / "Application Support").exists()
