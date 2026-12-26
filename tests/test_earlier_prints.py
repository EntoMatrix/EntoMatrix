"""The print queue's button to the folder with the printed sheets."""
import app.ui.labels_tab as labels_tab


def test_the_newest_print_is_selected_or_the_empty_folder_shown(tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(labels_tab, "printed_pdf_dir", lambda: tmp_path)
    monkeypatch.setattr(labels_tab.file_manager, "reveal", shown.append)
    labels_tab._show_earlier_prints()
    for name in ("labels_20261020-225135.pdf", "labels_20261023-103720.pdf", "zz_other.pdf"):
        (tmp_path / name).touch()
    labels_tab._show_earlier_prints()
    assert shown == [tmp_path, tmp_path / "labels_20261023-103720.pdf"]
