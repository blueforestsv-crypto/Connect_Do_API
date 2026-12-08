"""Mi canción de hoy."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from app.api.routes.songs import SongIn
from app.models.song import DailySong
from tests.test_offer_match import _execute
from tests.test_people_and_applications import me_id
from tests.test_publication_interactions import make_user
from tests.test_suggestions import _connect

SONG = {
    "title": "NUEVAYoL",
    "artist": "Bad Bunny",
    "artwork_url": "https://is1-ssl.mzstatic.com/image/thumb/a/100x100bb.jpg",
    "apple_url": "https://music.apple.com/sv/album/nuevayol/1?i=2",
    "note": " temazo ",
}


# Sin base de datos ------------------------------------------------------------
@pytest.mark.parametrize(
    "bad",
    [
        {"apple_url": "http://music.apple.com/x"},
        {"apple_url": "https://music.apple.com.malo.com/x"},
        {"apple_url": "https://malo.com/music.apple.com"},
        {"apple_url": "https://music.apple.com@malo.com/x"},
        {"apple_url": "javascript:alert(1)"},
        {"artwork_url": "https://malomzstatic.com/a.jpg"},
        {"title": "  "},
        {"note": "x" * 81},
    ],
)
def test_canciones_invalidas(bad):
    with pytest.raises(ValueError):
        SongIn(**{**SONG, **bad})


# Con base de datos ------------------------------------------------------------
async def _user(client, name):
    headers = await make_user(client, f"{name.lower()}@ues.edu.sv", name)
    # Crea el perfil.
    await client.patch("/profiles/me", headers=headers, json={"bio": "Hola"})
    return headers, await me_id(client, headers)


async def _set(client, headers, **extra):
    response = await client.put("/songs/me", headers=headers, json={**SONG, **extra})
    assert response.status_code == 200, response.text
    return response.json()


async def _list(client, headers):
    response = await client.get("/songs", headers=headers)
    assert response.status_code == 200, response.text
    return [(s["name"].split()[0], s["title"]) for s in response.json()]


async def _react(client, headers, owner, emoji="🔥"):
    return await client.put(
        f"/songs/{owner}/reaction", headers=headers, json={"emoji": emoji}
    )


async def test_quien_ve_mi_cancion(client):
    ana, ana_id = await _user(client, "Ana")
    luis, luis_id = await _user(client, "Luis")
    eva, _ = await _user(client, "Eva")
    await _connect(client, ana, luis, luis_id)
    await client.post(f"/users/{ana_id}/follow", headers=eva)
    assert (await _set(client, ana))["note"] == "temazo"
    await _set(client, luis, title="Otra")

    assert await _list(client, ana) == [("Ana", "NUEVAYoL"), ("Luis", "Otra")]
    assert await _list(client, luis) == [("Luis", "Otra"), ("Ana", "NUEVAYoL")]
    assert await _list(client, eva) == [("Ana", "NUEVAYoL")]
    profile = (await client.get(f"/profiles/{ana_id}", headers=eva)).json()
    assert profile["song"]["title"] == "NUEVAYoL"

    # Perfil privado: solo sus contactos.
    await client.patch("/profiles/me", headers=ana, json={"is_private": True})
    assert await _list(client, eva) == []
    assert (await _react(client, eva, ana_id)).status_code == 404
    profile = (await client.get(f"/profiles/{ana_id}", headers=eva)).json()
    assert profile["song"] is None
    assert len(await _list(client, luis)) == 2

    # Bloqueada, no se ve.
    await client.post(f"/users/{luis_id}/block", headers=ana)
    assert await _list(client, luis) == [("Luis", "Otra")]


async def test_dura_24_horas_y_se_reemplaza(client):
    ana, ana_id = await _user(client, "Ana")
    luis, luis_id = await _user(client, "Luis")
    await _connect(client, ana, luis, luis_id)
    await _set(client, ana)
    await _react(client, luis, ana_id)

    # Otra canción: empieza sin reacciones.
    second = await _set(client, ana, title="Nueva", note=None)
    assert (second["title"], second["reactions"], second["note"]) == ("Nueva", {}, None)

    await _execute(
        update(DailySong).values(created_at=datetime.now(UTC) - timedelta(hours=25))
    )
    assert await _list(client, luis) == []
    assert (await _react(client, luis, ana_id)).status_code == 404

    await _set(client, ana)
    assert (await client.delete("/songs/me", headers=ana)).status_code == 204
    assert await _list(client, ana) == []


async def test_reacciones(client):
    ana, ana_id = await _user(client, "Ana")
    luis, luis_id = await _user(client, "Luis")
    await _connect(client, ana, luis, luis_id)
    await _set(client, ana)

    assert (await _react(client, ana, ana_id)).status_code == 400
    assert (await _react(client, luis, ana_id, "🍆")).status_code == 422
    first = (await _react(client, luis, ana_id)).json()
    assert (first["my_reaction"], first["reactions"]) == ("🔥", {"🔥": 1})
    assert first["reactors"] == []  # solo el dueño ve quiénes
    changed = (await _react(client, luis, ana_id, "😭")).json()
    assert changed["reactions"] == {"😭": 1}

    (mine,) = (await client.get("/songs", headers=ana)).json()
    assert [(r["name"], r["emoji"]) for r in mine["reactors"]] == [
        ("Luis Prueba", "😭")
    ]

    removed = await client.delete(f"/songs/{ana_id}/reaction", headers=luis)
    assert removed.json()["my_reaction"] is None
    await _react(client, luis, ana_id)
    # Cambiar o quitar no repite el aviso.
    notices = (await client.get("/notifications", headers=ana)).json()
    assert len([n for n in notices if n["type"] == "song"]) == 1


async def test_las_empresas_no_ponen_cancion(client):
    company, _ = await _user(client, "Empresa")
    await client.put(
        "/auth/account-type",
        headers=company,
        json={"account_type": "company", "company_name": "Empresa SV"},
    )
    response = await client.put("/songs/me", headers=company, json=SONG)
    assert response.status_code == 403
