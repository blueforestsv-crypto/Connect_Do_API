"""Descubrir talento (Connect It)."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from app.api.routes import discover
from app.models.talent import TalentDecision
from tests.test_challenges import _challenge, _company, _send
from tests.test_offer_match import _execute
from tests.test_people_and_applications import make_job, me_id
from tests.test_publication_interactions import make_user

URL = "/company/discover"


async def _student(client, name, skills=("Excel",), **profile):
    headers = await make_user(client, f"{name.lower()}@ues.edu.sv", name)
    await client.patch(
        "/profiles/me",
        headers=headers,
        json={
            "career": "Ingeniería",
            "university": "Universidad Secreta",
            "skills": list(skills),
            **profile,
        },
    )
    return headers, await me_id(client, headers)


async def _cards(client, company):
    response = await client.get(URL, headers=company)
    assert response.status_code == 200, response.text
    return response.json()


async def _decide(client, company, student_id, decision, publication_id=None):
    return await client.put(
        f"{URL}/{student_id}",
        headers=company,
        json={"decision": decision, "publication_id": publication_id},
    )


async def _people(client, company):
    return (await client.get(f"{URL}/people", headers=company)).json()


async def test_cartas_a_ciegas_y_por_compatibilidad(client):
    company = await _company(client)
    job = await make_job(client, company)
    await client.patch(
        f"/publications/{job}", headers=company, json={"skills": ["Flutter", "SQL"]}
    )
    _, luis = await _student(client, "Luis", ["Flutter"])
    _, ana = await _student(client, "Ana", ["SQL", "Flutter"])
    _, eva = await _student(client, "Eva", ["Canto"])
    # Estos no aparecen.
    await _student(client, "Privada", is_private=True)
    await make_user(client, "vacio@ues.edu.sv", "Vacío")
    await _company(client, "otra@empresa.com")
    applied, _ = await _student(client, "Postulado")
    await client.post("/applications", headers=applied, json={"publication_id": job})

    response = await client.get(URL, headers=company)
    data = response.json()
    assert [c["id"] for c in data["cards"]] == [ana, luis, eva]
    assert [c["match_percent"] for c in data["cards"]] == [100, 50, 0]
    assert data["cards"][0]["best_publication_id"] == job
    assert data["cards"][2]["best_publication_id"] is None
    # A ciegas de verdad: el servidor no manda quién es.
    for secret in ("Ana", "Luis", "Prueba", "Secreta", "@ues.edu.sv"):
        assert secret not in response.text

    # Los estudiantes no tienen acceso.
    assert (await client.get(URL, headers=applied)).status_code == 403


async def test_guardar_pasar_y_deshacer(client):
    company = await _company(client)
    _, ana = await _student(client, "Ana")
    luis_headers, luis = await _student(client, "Luis")

    saved = await _decide(client, company, ana, "saved")
    assert saved.json()["name"] == "Ana Prueba"  # ahora sí se sabe quién es
    passed = await _decide(client, company, luis, "passed")
    assert passed.status_code == 200
    assert passed.json() is None  # a quien se deja pasar no se le descubre
    assert [p["id"] for p in await _people(client, company)] == [ana]
    data = await _cards(client, company)
    assert data["cards"] == []
    assert data["remaining"] == discover.DAILY_CARDS - 2

    # Deshacer devuelve la carta.
    await client.delete(f"{URL}/{luis}", headers=company)
    data = await _cards(client, company)
    assert [c["id"] for c in data["cards"]] == [luis]
    assert data["remaining"] == discover.DAILY_CARDS - 1

    # Quien se dejó pasar vuelve a salir tiempo después.
    await _decide(client, company, luis, "passed")
    await _execute(
        update(TalentDecision).values(created_at=datetime.now(UTC) - timedelta(days=61))
    )
    assert [c["id"] for c in (await _cards(client, company))["cards"]] == [luis]
    # Decidir esa carta cuenta hoy.
    await _decide(client, company, luis, "saved")
    assert (await _cards(client, company))["remaining"] == discover.DAILY_CARDS - 1

    # Si cierra su perfil, deja de verse.
    await client.patch("/profiles/me", headers=luis_headers, json={"is_private": True})
    assert [p["id"] for p in await _people(client, company)] == [ana]
    assert (await _decide(client, company, luis, "saved")).status_code == 404

    # Quitar un guardado de otro día no libera cartas de hoy ni lo repite.
    await client.delete(f"{URL}/{ana}", headers=company)
    assert await _people(client, company) == []


async def test_limite_del_dia(client, monkeypatch):
    monkeypatch.setattr(discover, "DAILY_CARDS", 2)
    company = await _company(client)
    ids = [(await _student(client, name))[1] for name in ("Ana", "Luis", "Eva")]
    assert len((await _cards(client, company))["cards"]) == 2

    await _decide(client, company, ids[0], "saved")
    await _decide(client, company, ids[1], "passed")
    data = await _cards(client, company)
    assert (data["cards"], data["remaining"]) == ([], 0)
    assert (await _decide(client, company, ids[2], "saved")).status_code == 400

    # Invitar a un guardado no gasta cartas.
    job = await make_job(client, company)
    assert (await _decide(client, company, ids[0], "invited", job)).status_code == 200

    # Mañana hay cartas nuevas.
    await _execute(
        update(TalentDecision).values(created_at=datetime.now(UTC) - timedelta(days=1))
    )
    assert [c["id"] for c in (await _cards(client, company))["cards"]] == [ids[2]]


async def test_invitar(client):
    company = await _company(client)
    other = await _company(client, "otra@empresa.com")
    ana_headers, ana = await _student(client, "Ana")
    luis_headers, luis = await _student(client, "Luis")
    job = await make_job(client, company)
    closed = await make_job(client, company)
    await client.patch(
        f"/publications/{closed}/close", headers=company, json={"closed": True}
    )
    foreign = await make_job(client, other)

    # Solo a una vacante propia y abierta.
    for bad in (None, closed, foreign):
        response = await _decide(client, company, ana, "invited", bad)
        assert response.status_code == 400, bad
    assert await _people(client, company) == []

    invited = await _decide(client, company, ana, "invited", job)
    assert invited.status_code == 200, invited.text
    assert invited.json()["responded"] is False

    # Le llega un solo aviso, que abre la vacante.
    again = await _decide(client, company, ana, "invited", job)
    assert again.status_code == 400
    undone = await client.delete(f"{URL}/{ana}", headers=company)
    assert undone.status_code == 400
    notices = (await client.get("/notifications", headers=ana_headers)).json()
    notices = [n for n in notices if n["title"] == "¡Una empresa se fijó en ti!"]
    assert len(notices) == 1
    assert notices[0]["type"] == "opportunity"
    assert notices[0]["related_publication_id"] == job

    # Se ve cuando responde.
    await client.post(
        "/applications", headers=ana_headers, json={"publication_id": job}
    )
    (person,) = await _people(client, company)
    assert (person["decision"], person["responded"]) == ("invited", True)

    # También a un reto.
    challenge = await _challenge(client, company)
    await _decide(client, company, luis, "invited", challenge)
    await _send(client, luis_headers, challenge)
    people = {p["id"]: p for p in await _people(client, company)}
    assert people[luis]["publication_title"] == "Diseña nuestro logo"
    assert people[luis]["responded"] is True


async def test_no_se_puede_revelar_a_cualquiera(client):
    """Decidir sobre alguien que no sale en las cartas no revela su nombre."""
    company = await _company(client)
    _, private = await _student(client, "Privada", is_private=True)
    other = await me_id(client, await _company(client, "otra@empresa.com"))
    for target in (private, other, await me_id(client, company)):
        response = await _decide(client, company, target, "saved")
        assert response.status_code == 404
