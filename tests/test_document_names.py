"""Names of the scans of a permit or loan, as the forms write them."""
import pytest

from app.services import media, permits
from app.ui import document_box as box


def test_names_are_written_changed_and_emptied(session, tmp_path, monkeypatch):
    monkeypatch.setattr(media, "media_dir", lambda: tmp_path)
    permit = permits.save_permit(session, None, permits.PermitInput(title="P", kind="permit"))
    docs = [{"name": "a.pdf", "data": b"%PDF a", "title": " Permit 2024 "},
            {"name": "b.pdf", "data": b"%PDF b", "title": " "}]
    box.commit_documents(session, docs, [], permit.id, permits)
    session.expire(permit, ["documents"])
    assert [d.title for d in permit.documents] == ["Permit 2024", None]
    assert [box.shown(d)[0] for d in permit.documents] == ["Permit 2024", "b.pdf"]
    listed = box.entries(permit.documents)
    listed[0]["title"], listed[1]["title"] = "", "Extension"
    box.commit_documents(session, listed, permit.documents, permit.id, permits)
    assert [d.title for d in permit.documents] == [None, "Extension"]
    with pytest.raises(ValueError, match="removed elsewhere"):
        box.commit_documents(session, [{"id": 999999, "name": "old.pdf", "title": ""}], [], permit.id, permits)
    # The same file twice would keep only one of the names.
    with pytest.raises(ValueError, match="same file"):
        box.commit_documents(session, box.entries(permit.documents) + [
            {"name": "copy.pdf", "data": b"%PDF b", "title": "Other"}], permit.documents, permit.id, permits)


@pytest.mark.parametrize("label, path, expected", [
    ("Extension 2025", "ab/x.pdf", "Extension 2025.pdf"), ("scan.PDF", "ab/x.pdf", "scan.PDF"),
    ("v. 2", "ab/x.jpg", "v. 2.jpg"),
    ("Extension 2026/27", "ab/x.pdf", "Extension 2026-27.pdf")])
def test_a_saved_copy_keeps_its_ending(label, path, expected):
    assert box.copy_name(label, path) == expected
