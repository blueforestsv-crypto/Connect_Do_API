"""Compartir publicaciones: en el inicio propio y con enlace."""

import uuid

from sqlalchemy import update

from app.models.publication import Publication
from app.services import media_service
from tests.test_offer_match import _execute
from tests.test_people_and_applications import make_job, me_id
from tests.test_publication_interactions import make_publication, make_user
from tests.test_suggestions import _connect, _user


async def _share(client, headers, post, **data):
    return await client.post(
        f"/publications/{post}/share", headers=headers, json={"text": "Miren", **data}
    )


async def _feed(client, headers):
    return (await client.get("/publications", headers=headers)).json()


async def test_compartir_en_mi_inicio(client):
    ana, ana_id = await _user(client, "Ana")
    luis, _ = await _user(client, "Luis")
    eva, _ = await _user(client, "Eva")
    post = await make_publication(client, ana, visibility="public")

    shared = await _share(client, luis, post, visibility="public")
    assert shared.status_code == 201, shared.text
    data = shared.json()
    assert (data["description"], data["shared_id"]) == ("Miren", post)
    assert data["shared"]["author"]["id"] == ana_id

    # Compartir lo compartido apunta a la original; el texto es opcional.
    again = (await _share(client, eva, data["id"], text="")).json()
    assert again["shared_id"] == post

    original = (await client.get(f"/publications/{post}", headers=eva)).json()
    assert original["shares_count"] == 2
    notices = (await client.get("/notifications", headers=ana)).json()
    shares = [n for n in notices if n["type"] == "share"]
    assert len(shares) == 2
    assert {n["related_publication_id"] for n in shares} == {post}

    # Si la borran, la compartida queda pero sin la original.
    await client.delete(f"/publications/{post}", headers=ana)
    left = [p for p in await _feed(client, eva) if p["shared_id"]]
    assert len(left) == 2
    assert all(p["shared"] is None for p in left)
    assert (await _share(client, eva, data["id"])).status_code == 404


async def test_se_puede_compartir_de_empresas(client):
    company = await make_user(client, "rrhh@techsv.com", "Empresa")
    job = await make_job(client, company)
    luis, _ = await _user(client, "Luis")
    shared = (await _share(client, luis, job)).json()
    assert shared["type"] == "general"  # no se vuelve una oferta
    assert shared["shared"]["type"] == "job"


async def test_lo_que_no_es_publico_no_se_comparte(client):
    ana, _ = await _user(client, "Ana")
    luis, luis_id = await _user(client, "Luis")
    await _connect(client, ana, luis, luis_id)
    post = await make_publication(client, ana, visibility="contacts")
    assert (await _share(client, luis, post)).status_code == 400
    assert (await _share(client, luis, uuid.uuid4())).status_code == 404

    # Ni lo de un perfil privado.
    public = await make_publication(client, ana, visibility="public")
    await client.patch("/profiles/me", headers=ana, json={"is_private": True})
    assert (await _share(client, luis, public)).status_code == 400


async def test_compartir_no_salta_bloqueos_ni_privacidad(client):
    ana, ana_id = await _user(client, "Ana")
    luis, _ = await _user(client, "Luis")
    eva, _ = await _user(client, "Eva")
    post = await make_publication(client, ana, visibility="public")
    share = (await _share(client, luis, post, visibility="public")).json()["id"]

    async def seen(headers):
        data = (await client.get(f"/publications/{share}", headers=headers)).json()
        return data["shared"] is not None

    assert await seen(eva)
    await client.post(f"/users/{ana_id}/block", headers=eva)
    assert not await seen(eva)
    # Si después la vuelve privada, deja de verse también ahí.
    await client.patch(
        f"/publications/{post}", headers=ana, json={"visibility": "contacts"}
    )
    assert not await seen(luis)
    assert await seen(ana)


async def test_pagina_del_enlace(client, monkeypatch):
    monkeypatch.setattr(media_service.settings, "cloudinary_cloud_name", "connectdo")
    ana, _ = await _user(client, "Ana")
    post = await make_publication(client, ana, visibility="public")
    await _execute(
        update(Publication)
        .where(Publication.id == uuid.UUID(post))
        .values(
            description='<script>alert(1)</script> "hola"',
            media_items=[
                {
                    "type": "image",
                    "url": "https://res.cloudinary.com/connectdo/image/upload/v1/connect_do/post/u/a.png",
                }
            ],
        )
    )
    page = await client.get(f"/p/{post}")
    assert page.status_code == 200
    assert "Ana Prueba en Connect Do" in page.text
    assert "<script>" not in page.text
    assert "&lt;script&gt;" in page.text
    assert "/upload/c_limit,w_1000,q_auto,f_jpg/v1/connect_do/post/u/a.png" in page.text
    assert f"intent://p/{post}#Intent;scheme=connectdo" in page.text
    assert "@ues.edu.sv" not in page.text

    share = (await _share(client, ana, post, visibility="public")).json()["id"]
    assert "&lt;script&gt;" in (await client.get(f"/p/{share}")).text

    # Lo que no es público no se muestra.
    await client.patch(
        f"/publications/{post}", headers=ana, json={"visibility": "contacts"}
    )
    for link in (post, share, uuid.uuid4()):
        hidden = await client.get(f"/p/{link}")
        assert hidden.status_code == 404
        assert "Ana" not in hidden.text
        assert "alert" not in hidden.text


async def test_assetlinks(client):
    data = (await client.get("/.well-known/assetlinks.json")).json()
    assert data[0]["target"]["package_name"] == "com.blueforest.connectdo"


async def test_el_dueno_no_se_avisa_a_si_mismo(client):
    ana, _ = await _user(client, "Ana")
    assert await me_id(client, ana)
    post = await make_publication(client, ana, visibility="public")
    await _share(client, ana, post)
    notices = (await client.get("/notifications", headers=ana)).json()
    assert [n for n in notices if n["type"] == "share"] == []
