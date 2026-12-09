"""Profile photos: who may change them, what is stored, and the signed links that show them."""
from __future__ import annotations

import io
import time

from PIL import Image

from app.core.permissions import Role
from app.services import photos, privacy
from app.services.documents import path_of
from tests.conftest import login, make_employee, make_user

V1 = "/api/v1"


def _picture(fmt: str = "PNG", size=(800, 600), colour=(10, 148, 102), **save) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA" if fmt == "PNG" else "RGB", size, colour).save(buf, fmt, **save)
    return buf.getvalue()


def _upload(client, headers, emp_id: int, data: bytes, name: str = "me.png", content_type: str = "image/png"):
    return client.post(f"{V1}/employees/{emp_id}/photo", files={"file": (name, data, content_type)}, headers=headers)


def test_own_photo_is_redrawn_without_hidden_data_and_shown_through_a_signed_link(client, db):
    me = make_employee(db)
    headers = login(client, make_user(db, Role.EMPLOYEE, employee=me).email)
    exif = Image.Exif()
    exif[0x010F] = "SecretPhoneMaker"  # camera make: like GPS, it must not be kept
    exif[0x0112] = 6  # "rotate 90°": applied to the picture, then dropped
    phone = _picture("JPEG", size=(900, 600), exif=exif.tobytes())

    res = _upload(client, headers, me.id, phone, "IMG_0001.JPG", "image/jpeg")
    assert res.status_code == 200, res.text
    url = res.json()["photo_url"]
    assert url.startswith(f"{V1}/employees/{me.id}/photo?v=")
    db.refresh(me)
    assert me.photo_filename.startswith("photos/") and "IMG_0001" not in me.photo_filename
    stored = path_of(me.photo_filename).read_bytes()
    assert b"SecretPhoneMaker" not in stored
    with Image.open(io.BytesIO(stored)) as im:
        assert (im.format, im.size) == ("JPEG", (photos.SIDE, photos.SIDE))
        assert not im.getexif()

    shown = client.get(url)  # no sign-in token: the signed link is the permission
    assert shown.status_code == 200
    assert shown.headers["content-type"] == "image/jpeg" and shown.content == stored
    assert shown.headers["cache-control"] == "no-store"  # personal data: not kept in browser caches
    assert client.get(f"{V1}/auth/me", headers=headers).json()["photo_url"] == url


def test_a_link_stops_working_when_it_is_changed_expires_or_the_photo_changes(client, db):
    hr = login(client, make_user(db, Role.HR, employee=make_employee(db)).email)
    emp, other = make_employee(db), make_employee(db)
    first = _upload(client, hr, emp.id, _picture()).json()["photo_url"]
    db.refresh(emp)
    first_file = path_of(emp.photo_filename)

    assert client.get(first.replace("sig=", "sig=0")).status_code == 404
    assert client.get(first.replace(f"/employees/{emp.id}/", f"/employees/{other.id}/")).status_code == 404
    assert client.get(photos.url_for(emp.id, emp.photo_filename, now=time.time() - 3 * 3600)).status_code == 404  # expired
    assert client.get(photos.url_for(emp.id, emp.photo_filename, now=time.time() + 6 * 3600)).status_code == 404  # too far ahead

    second = _upload(client, hr, emp.id, _picture("JPEG", colour=(200, 60, 60)), "new.jpg", "image/jpeg").json()["photo_url"]
    assert second != first
    assert client.get(first).status_code == 404 and client.get(second).status_code == 200
    assert not first_file.exists()  # the old photo is deleted
    listed = client.get(f"{V1}/employees", params={"search": emp.employee_code}, headers=hr).json()["items"]
    assert listed[0]["photo_url"] == second
    assert client.get(f"{V1}/employees/{emp.id}", headers=hr).json()["photo_url"] == second

    assert client.delete(f"{V1}/employees/{emp.id}/photo", headers=hr).json() == {"photo_url": None}
    assert client.get(second).status_code == 404
    db.refresh(emp)
    assert emp.photo_filename is None


def test_only_the_person_or_someone_who_updates_employees_may_change_a_photo(client, db):
    boss = make_employee(db)
    report = make_employee(db, manager=boss)
    stranger = make_employee(db)
    manager = login(client, make_user(db, Role.MANAGER, employee=boss).email)
    employee = login(client, make_user(db, Role.EMPLOYEE, employee=report).email)

    assert _upload(client, manager, report.id, _picture()).status_code == 403  # can see the report, can't edit them
    assert client.delete(f"{V1}/employees/{report.id}/photo", headers=manager).status_code == 403
    assert _upload(client, employee, stranger.id, _picture()).status_code == 404  # can't even see them
    assert _upload(client, employee, report.id, _picture()).status_code == 200  # their own
    assert _upload(client, manager, boss.id, _picture()).status_code == 200


def test_only_real_pictures_of_a_sensible_size_are_accepted(client, db):
    hr = login(client, make_user(db, Role.HR, employee=make_employee(db)).email)
    emp = make_employee(db)
    cases = [
        (_picture("GIF"), "me.gif", "invalid_file_type"),
        (b"MZ\x90\x00 this is a program, not a picture", "me.png", "invalid_file_content"),
        (b"\xff\xd8\xff" + b"0" * (photos.MAX_PHOTO_BYTES + 10), "big.jpg", "file_too_large"),
        (_picture("PNG", size=(10_000, 7_000)), "huge.png", "file_too_large"),  # small file, 70 megapixels once opened
        (b"", "empty.png", "empty_file"),
    ]
    for data, name, code in cases:
        res = _upload(client, hr, emp.id, data, name)
        assert res.status_code in (400, 413), (name, res.status_code, res.text)
        if res.status_code == 400:
            assert res.json()["code"] == code, (name, res.json())
    db.refresh(emp)
    assert emp.photo_filename is None
    # a transparent PNG is accepted, with white behind it
    assert _upload(client, hr, emp.id, _picture("PNG", size=(200, 300), colour=(0, 0, 0, 0))).status_code == 200
    db.refresh(emp)
    with Image.open(path_of(emp.photo_filename)) as im:
        assert im.size == (200, 200) and im.getpixel((100, 100)) == (255, 255, 255)


def test_erasing_or_deleting_an_employee_deletes_the_photo(client, db):
    hr = login(client, make_user(db, Role.HR, employee=make_employee(db)).email)
    erased, deleted = make_employee(db), make_employee(db)
    url = _upload(client, hr, erased.id, _picture()).json()["photo_url"]
    _upload(client, hr, deleted.id, _picture())
    db.refresh(erased)
    db.refresh(deleted)
    files = [path_of(erased.photo_filename), path_of(deleted.photo_filename)]

    privacy.erase_employee(db, erased)
    db.commit()
    assert erased.photo_filename is None and not files[0].exists()
    assert client.get(url).status_code == 404
    assert _upload(client, hr, erased.id, _picture()).status_code == 400  # erased records take no new photo

    assert client.delete(f"{V1}/employees/{deleted.id}", headers=hr).status_code == 200
    assert not files[1].exists()
