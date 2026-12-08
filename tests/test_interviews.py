"""Agendar entrevistas."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from app.api.routes.interviews import InterviewIn, _when
from app.models.interview import Interview
from tests.test_offer_match import _execute
from tests.test_people_and_applications import make_job
from tests.test_publication_interactions import make_user


def _slot(days=2, minutes=0) -> str:
    moment = datetime.now(UTC).replace(microsecond=0, second=0)
    return (moment + timedelta(days=days, minutes=minutes)).isoformat()


# Sin base de datos ------------------------------------------------------------
@pytest.mark.parametrize(
    "data",
    [
        {"slots": [_slot(-1)]},
        {"slots": [_slot(120)]},
        {"slots": []},
        {"slots": [_slot(n) for n in (1, 2, 3, 4)]},
        {"slots": ["2030-01-01T10:00:00"]},  # sin zona horaria
        {"mode": "in_person", "place": "  "},
    ],
)
def test_propuestas_invalidas(data):
    with pytest.raises(ValueError):
        InterviewIn(**{"slots": [_slot()], "mode": "video", **data})


def test_la_hora_del_aviso_es_la_de_el_salvador():
    moment = datetime(2026, 12, 9, 3, 5, tzinfo=UTC)
    assert _when(moment) == "martes 8/12 a las 9:05 p. m."


# Con base de datos ------------------------------------------------------------
async def _apply(client, job, name):
    headers = await make_user(client, f"{name.lower()}@ues.edu.sv", name)
    response = await client.post(
        "/applications", headers=headers, json={"publication_id": job}
    )
    assert response.status_code == 201, response.text
    return headers, response.json()["id"]


async def _setup(client):
    company = await make_user(client, "rrhh@techsv.com", "Empresa")
    job = await make_job(client, company)
    ana, application = await _apply(client, job, "Ana")
    return company, job, ana, application


async def _propose(client, headers, application, *slots, **extra):
    return await client.put(
        f"/applications/{application}/interview",
        headers=headers,
        json={"slots": list(slots) or [_slot()], "mode": "video", **extra},
    )


async def _answer(client, headers, application, slot=None, reply=None):
    return await client.post(
        f"/applications/{application}/interview/answer",
        headers=headers,
        json={"slot": slot, "reply": reply},
    )


async def _notices(client, headers):
    response = await client.get("/notifications", headers=headers)
    return [n["message"] for n in response.json() if n["title"] == "Entrevista"]


async def _mine(client, headers):
    return (await client.get("/applications/me", headers=headers)).json()[0]


async def test_proponer_y_confirmar(client):
    company, _, ana, application = await _setup(client)
    first, second = _slot(2), _slot(3)

    proposed = await _propose(
        client, company, application, second, first, place="https://meet.google.com/x"
    )
    assert proposed.status_code == 200, proposed.text
    data = proposed.json()
    assert data["status"] == "interview"
    assert data["responded_at"] is not None
    assert data["interview"]["status"] == "proposed"

    mine = await _mine(client, ana)
    slots = mine["interview"]["slots"]
    assert len(slots) == 2 and slots == sorted(slots)
    assert "Elige tu horario" in (await _notices(client, ana))[0]

    # Solo el estudiante, y solo un horario propuesto.
    assert (await _answer(client, company, application, slots[0])).status_code == 404
    assert (await _answer(client, ana, application, _slot(5))).status_code == 400

    confirmed = await _answer(client, ana, application, slots[0])
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["interview"]["status"] == "confirmed"
    received = (await client.get("/applications/received", headers=company)).json()
    assert received[0]["interview"]["starts_at"] is not None
    assert "confirmó" in (await _notices(client, company))[0]
    assert (await _answer(client, ana, application, slots[1])).status_code == 400

    # Después puede avisar que no irá.
    declined = await _answer(client, ana, application, reply="Tengo parcial")
    assert declined.json()["interview"]["status"] == "declined"
    assert declined.json()["interview"]["reply"] == "Tengo parcial"
    assert (await _answer(client, ana, application, slots[0])).status_code == 400

    # Y la empresa propone de nuevo.
    again = (await _propose(client, company, application)).json()["interview"]
    assert (again["status"], again["reply"]) == ("proposed", None)


async def test_dos_personas_no_toman_la_misma_hora(client):
    company, job, ana, first = await _setup(client)
    luis, second = await _apply(client, job, "Luis")
    slot, later = _slot(2), _slot(2, 30)

    # Se le propone lo mismo a las dos; la primera que elige se lo queda.
    for application in (first, second):
        assert (
            await _propose(client, company, application, slot, later)
        ).status_code == 200
    assert (await _answer(client, ana, first, slot)).status_code == 200
    assert (await _answer(client, luis, second, slot)).status_code == 409
    # 30 minutos después ya está libre.
    assert (await _answer(client, luis, second, later)).status_code == 200

    # La empresa tampoco puede proponer una hora que se cruza.
    eva, third = await _apply(client, job, "Eva")
    assert (await _propose(client, company, third, _slot(2, 15))).status_code == 409
    # Si se cancela, la hora queda libre.
    await client.delete(f"/applications/{first}/interview", headers=company)
    assert (await _propose(client, company, third, slot)).status_code == 200


async def test_cancelar_descartar_y_retirar(client):
    company, _, ana, application = await _setup(client)
    url = f"/applications/{application}/interview"
    assert (await client.delete(url, headers=company)).status_code == 400

    await _propose(client, company, application)
    assert (await client.delete(url, headers=ana)).status_code == 404
    cancelled = await client.delete(url, headers=company)
    assert cancelled.json()["interview"]["status"] == "cancelled"
    assert "canceló" in (await _notices(client, ana))[0]

    # Descartar a la persona cancela su entrevista.
    await _propose(client, company, application)
    rejected = await client.patch(
        f"/applications/{application}", headers=company, json={"status": "rejected"}
    )
    assert rejected.json()["interview"]["status"] == "cancelled"
    assert (await _propose(client, company, application)).status_code == 400

    # Retirarse con una entrevista pendiente le avisa a la empresa.
    await client.patch(
        f"/applications/{application}", headers=company, json={"status": "reviewed"}
    )
    await _propose(client, company, application)
    gone = await client.delete(f"/applications/{application}", headers=ana)
    assert gone.status_code == 204
    assert "retiró" in (await _notices(client, company))[0]


async def test_horario_que_ya_paso_y_permisos(client):
    company, _, ana, application = await _setup(client)
    other = await make_user(client, "otra@empresa.com", "Otra")
    assert (await _propose(client, other, application)).status_code == 404
    assert (await _propose(client, ana, application)).status_code == 404
    assert (await _answer(client, ana, application)).status_code == 400

    await _propose(client, company, application)
    past = _slot(-1)
    await _execute(update(Interview).values(slots=[past]))
    assert (await _answer(client, ana, application, past)).status_code == 400
