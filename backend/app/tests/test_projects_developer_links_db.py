"""Control Center DF-11 — projects, and each listing linked to its developer and project.

* a listing is linked to the saved developer it names (the public developer page's slug), by
  whichever path writes its content; only a change of the developer's NAME relinks it, so a
  renamed saved developer keeps its listings;
* a developer saved for the first time picks up the listings that already name it;
* 0058 links the listings that existed before it, with the same slug rule;
* the team enters projects in the admin (audited) and files a listing under one; deleting a
  project or a saved developer only unlinks.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.slugs import developer_slug
from app.models import Property
from app.services import developer_service, listing_service
from app.tests.conftest import _migration
from app.tests.test_admin_property_guards_db import _admin_session, _form, _seed_property


def _content(name: str | None, **extra) -> dict:
    return {"developer": {"name": name}, **extra} if name is not None else dict(extra)


def _link(db, pid) -> str | None:
    value = db("SELECT developer_id FROM properties WHERE id=:i", i=pid)[0][0]
    return None if value is None else str(value)


async def _save_developer(asession, name: str):
    dev = await developer_service.remember(asession, {"name": name}, actor_id=None)
    await asession.commit()
    return dev


async def _write(asession, pid, content: dict, section: str = "developer") -> None:
    prop = await asession.get(Property, uuid.UUID(pid))
    await listing_service.apply_content(
        asession, prop=prop, new_content=content, section=section, actor_id=None
    )
    await asession.commit()


@pytest.mark.asyncio
async def test_a_listing_follows_the_developer_it_names(db, asession):
    dev = await _save_developer(asession, "Emaar Properties")
    pid = _seed_property(db, slug="link-a")
    assert _link(db, pid) is None

    # the same developer, written another way (case, spaces, punctuation): the same slug
    await _write(asession, pid, _content("  EMAAR properties "))
    assert _link(db, pid) == str(dev.id)

    # another section saved: the link stays
    await _write(asession, pid, _content("  EMAAR properties ", terms={"x": 1}), "terms")
    assert _link(db, pid) == str(dev.id)

    # a developer that is not saved: no link
    await _write(asession, pid, _content("Somebody Else"))
    assert _link(db, pid) is None
    # and the developer card cleared: no link
    await _write(asession, pid, _content("Emaar Properties"))
    await _write(asession, pid, {})
    assert _link(db, pid) is None


@pytest.mark.asyncio
async def test_a_renamed_developer_keeps_its_listings(db, asession):
    dev = await _save_developer(asession, "Old Name Dev")
    dev_id = dev.id
    pid = _seed_property(db, slug="link-b")
    await _write(asession, pid, _content("Old Name Dev"))
    db("UPDATE saved_developers SET name='New Name Dev', slug='new-name-dev' WHERE id=:i", i=dev_id)
    asession.expire_all()
    await _write(asession, pid, _content("Old Name Dev", terms={"y": 2}), "terms")
    assert _link(db, pid) == str(dev_id)


@pytest.mark.asyncio
async def test_a_developer_saved_first_time_picks_up_its_listings(db, asession):
    named = _seed_property(db, slug="link-c")
    other = _seed_property(db, slug="link-d")
    db(
        "UPDATE properties SET content = CAST(:c AS jsonb) WHERE id=:i",
        c='{"developer": {"name": "شركة الأفق"}}',
        i=named,
    )
    dev = await _save_developer(asession, "شركة الأفق")
    assert _link(db, named) == str(dev.id)
    assert _link(db, other) is None
    # saved again (an edit, not a first save): nothing else changes
    await _save_developer(asession, "شركة الأفق")
    assert _link(db, named) == str(dev.id)


@pytest.mark.asyncio
async def test_the_migration_links_older_listings_by_the_same_slug(db, asession, _sync_engine):
    names = ["Emaar  Properties", "DAMAC", "شركة الأفق للتطوير", "Sobha-Realty (LLC)", "Ünïcode Co"]
    mig = _migration("0058")
    for name in names:
        assert mig.slug(name) == developer_slug(name)  # the frozen copy matches the app

    dev = await _save_developer(asession, "Sobha Realty LLC")
    pid = _seed_property(db, slug="link-e")
    db(
        "UPDATE properties SET content = CAST(:c AS jsonb), developer_id = NULL WHERE id=:i",
        c='{"developer": {"name": "sobha-realty (llc)"}}',
        i=pid,
    )
    with _sync_engine.begin() as conn:
        mig.backfill(conn)
    assert _link(db, pid) == str(dev.id)


@pytest.mark.asyncio
async def test_projects_are_entered_in_the_admin_and_audited(client, db, asession):
    await _admin_session(client, db)
    dev = await _save_developer(asession, "Project Dev")
    r = await client.post(
        "/admin/project/create",
        data={
            "developer": str(dev.id),
            "name": "  Marina Heights ",
            "stage": "under_construction",
            "value": "25000000",
            "currency": "usd",
        },
    )
    assert r.status_code in (200, 302, 303), r.text[:300]
    proj_id, name, stage, currency, dev_id = db(
        "SELECT id, name, stage, currency, developer_id FROM projects"
    )[0]
    assert (name, stage, currency, dev_id) == (
        "Marina Heights",
        "under_construction",
        "USD",
        dev.id,
    )
    assert (
        db(
            "SELECT count(*) FROM audit_log WHERE action='project.created' AND entity_id=:i",
            i=str(proj_id),
        )[0][0]
        == 1
    )

    # refused, with nothing saved: a bad currency, a value of zero or not a number, the same
    # name again for this developer (any case)
    form = {"developer": str(dev.id), "name": "Other", "stage": "planned", "currency": "USD"}
    for bad, words in (
        ({"currency": "US"}, "three letters"),
        ({"value": "0"}, "more than zero"),
        ({"value": "NaN"}, "more than zero"),
        ({"name": "marina HEIGHTS"}, "already has a project"),
    ):
        r = await client.post("/admin/project/create", data={**form, **bad})
        assert r.status_code == 400 and words in r.text, (bad, r.text[:300])
    assert db("SELECT count(*) FROM projects")[0][0] == 1

    # edited: audited with before and after
    r = await client.post(
        f"/admin/project/edit/{proj_id}",
        data={**form, "name": "Marina Heights", "stage": "completed", "value": "25000000"},
    )
    assert r.status_code in (200, 302, 303), r.text[:300]
    before, after = db(
        "SELECT before, after FROM audit_log WHERE action='project.updated' AND entity_id=:i",
        i=str(proj_id),
    )[0]
    assert before["stage"] == "under_construction" and after["stage"] == "completed"

    # a listing of this developer filed under the project, from the property's own form
    pid = _seed_property(db, slug="link-f")
    await _write(asession, pid, _content("Project Dev"))
    r = await client.post(f"/admin/property/edit/{pid}", data=_form(db, pid, project=proj_id))
    assert r.status_code in (200, 302, 303), r.text[:300]
    assert db("SELECT project_id FROM properties WHERE id=:i", i=pid)[0][0] == proj_id
    # saved again unchanged: the audit sees no project change
    r = await client.post(f"/admin/property/edit/{pid}", data=_form(db, pid, title="Retitled"))
    assert r.status_code in (200, 302, 303), r.text[:300]
    last = db(
        "SELECT after FROM audit_log WHERE action='property.admin_edit' AND entity_id=:i "
        "ORDER BY created_at DESC LIMIT 1",
        i=pid,
    )[0][0]
    assert "project" not in last and last.get("title") == "Retitled"
    # a project of another developer is refused
    other = await _save_developer(asession, "Other Dev")
    other_proj = uuid.uuid4()
    db(
        "INSERT INTO projects (id, developer_id, name) VALUES (:i, :d, 'Elsewhere')",
        i=other_proj,
        d=other.id,
    )
    r = await client.post(f"/admin/property/edit/{pid}", data=_form(db, pid, project=other_proj))
    assert r.status_code == 400 and "another developer" in r.text
    assert db("SELECT project_id FROM properties WHERE id=:i", i=pid)[0][0] == proj_id

    # the pages that show the links open, and the developer link opens its profile page
    for url in ("/admin/property/list", f"/admin/property/details/{pid}", "/admin/project/list"):
        r = await client.get(url)
        assert r.status_code == 200, (url, r.text[:300])
        assert f"/admin/developers/profile/{dev.id}" in r.text, url
        assert "/admin/saved-developer/" not in r.text, url

    # deleting the project only unlinks the listing
    r = await client.delete(f"/admin/project/delete?pks={proj_id}")
    assert r.status_code in (200, 302, 303), r.text[:300]
    assert db("SELECT project_id FROM properties WHERE id=:i", i=pid)[0][0] is None
    assert (
        db(
            "SELECT count(*) FROM audit_log WHERE action='project.deleted' AND entity_id=:i",
            i=str(proj_id),
        )[0][0]
        == 1
    )


@pytest.mark.asyncio
async def test_a_project_name_is_unique_per_developer(db, asession):
    dev = await _save_developer(asession, "Unique Dev")
    db("INSERT INTO projects (developer_id, name) VALUES (:d, 'Palm One')", d=dev.id)
    with pytest.raises(IntegrityError):
        db("INSERT INTO projects (developer_id, name) VALUES (:d, 'PALM ONE')", d=dev.id)
    db("INSERT INTO projects (developer_id, name) VALUES (NULL, 'Palm One')")
    with pytest.raises(IntegrityError):
        db("INSERT INTO projects (name, stage) VALUES ('X', 'demolished')")


@pytest.mark.asyncio
async def test_a_new_listing_is_linked_and_moves_between_developers(db, asession):
    first = await _save_developer(asession, "First Builder")
    second = await _save_developer(asession, "Second Builder")
    prop = Property(
        title="Fresh",
        slug=f"fresh-{uuid.uuid4().hex[:6]}",
        location="Dubai",
        property_type="apartment",
        model="installment",
        total_value=1000,
        unit_price=10,
        content=_content("first builder"),
    )
    asession.add(prop)
    await asession.commit()
    assert _link(db, prop.id) == str(first.id)

    # renamed in the listing to another saved developer: linked to that one
    await _write(asession, str(prop.id), _content("Second Builder"))
    assert _link(db, prop.id) == str(second.id)

    # the saved developer deleted: the listing is unlinked, its own text stays
    await developer_service.delete_saved(asession, second, actor_id=None)
    await asession.commit()
    assert _link(db, prop.id) is None
    assert (
        db("SELECT content->'developer'->>'name' FROM properties WHERE id=:i", i=prop.id)[0][0]
        == "Second Builder"
    )


@pytest.mark.asyncio
async def test_a_first_save_never_takes_a_listing_from_its_developer(db, asession):
    kept = await _save_developer(asession, "Kept Dev")
    kept_id = kept.id
    pid = _seed_property(db, slug="link-g")
    await _write(asession, pid, _content("Kept Dev"))
    # the saved developer renamed; the listing still names the old name and stays with it
    db("UPDATE saved_developers SET name='Kept Dev 2', slug='kept-dev-2' WHERE id=:i", i=kept_id)
    asession.expire_all()
    # a new developer saved under the old name: the listing is not taken from its developer
    await _save_developer(asession, "Kept Dev")
    assert _link(db, pid) == str(kept_id)
