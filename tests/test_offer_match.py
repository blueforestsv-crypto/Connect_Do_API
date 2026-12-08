"""Compatibilidad con la oferta y plazo de respuesta."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from app.db.session import get_db_session
from app.main import app
from app.models.application import Application
from app.services.offer_service import match_skills
from tests.test_people_and_applications import make_job, me_id
from tests.test_publication_interactions import make_user


# Sin base de datos ------------------------------------------------------------
@pytest.mark.parametrize(
    ("wanted", "mine", "percent"),
    [
        (["Flutter", "SQL"], ["flutter"], 50),
        (["Inglés"], ["ingles avanzado"], 100),
        (["Inglés avanzado"], ["Inglés"], 0),
        (["React"], ["React.js"], 100),
        (["Java"], ["JavaScript"], 0),
        (["C"], ["C++", "C#"], 0),
        (["C++"], ["c++"], 100),
        (["Excel", "excel ", "SQL", "Git"], ["Excel", "SQL"], 67),
        (["Excel"], None, 0),
    ],
)
def test_compatibilidad(wanted, mine, percent):
    assert match_skills(wanted, mine)["percent"] == percent


def test_sin_habilidades_pedidas_no_hay_porcentaje():
    assert match_skills([], ["Excel"]) is None
    assert match_skills(None, ["Excel"]) is None


# Con base de datos ------------------------------------------------------------
async def _execute(statement) -> None:
    factory = app.dependency_overrides.get(get_db_session, get_db_session)
    generator = factory()
    session = await anext(generator)
    await session.execute(statement)
    await session.commit()
    await generator.aclose()


async def _set_offer(client, company, job, **data):
    response = await client.patch(f"/publications/{job}", headers=company, json=data)
    assert response.status_code == 200, response.text
    return response.json()


async def test_cada_estudiante_ve_su_compatibilidad(client):
    company = await make_user(client, "rrhh@techsv.com", "Empresa")
    ana = await make_user(client, "ana@ues.edu.sv", "Ana")
    job = await make_job(client, company)
    offer = await _set_offer(client, company, job, skills=["Flutter", "SQL"])
    # A la empresa no se le calcula.
    assert offer["skills"] == ["Flutter", "SQL"]
    assert offer["match"] is None

    await client.patch("/profiles/me", headers=ana, json={"skills": ["Flutter"]})
    seen = (await client.get(f"/publications/{job}", headers=ana)).json()
    assert seen["match"] == {
        "percent": 50,
        "matched": ["Flutter"],
        "missing": ["SQL"],
    }

    # La empresa ve la compatibilidad de quien se postula.
    await client.post("/applications", headers=ana, json={"publication_id": job})
    received = (await client.get("/applications/received", headers=company)).json()
    assert received[0]["match_percent"] == 50
    assert received[0]["respond_by"] is None


async def test_datos_de_oferta_invalidos(client):
    company = await make_user(client, "rrhh@techsv.com", "Empresa")
    job = await make_job(client, company)
    for bad in ({"response_days": 5}, {"skills": [f"h{i}" for i in range(7)]}):
        response = await client.patch(f"/publications/{job}", headers=company, json=bad)
        assert response.status_code == 422, bad


async def test_una_publicacion_normal_no_promete_respuesta(client):
    ana = await make_user(client, "ana@ues.edu.sv", "Ana")
    response = await client.post(
        "/publications",
        headers=ana,
        json={
            "type": "general",
            "title": "Hola a todos",
            "description": "Una publicación cualquiera.",
            "skills": ["Excel"],
            "response_days": 3,
        },
    )
    assert response.json()["skills"] == []
    assert response.json()["response_days"] is None


async def test_plazo_de_respuesta(client):
    company = await make_user(client, "rrhh@techsv.com", "Empresa")
    job = await make_job(client, company)
    await _set_offer(client, company, job, response_days=3)
    company_id = await me_id(client, company)

    ids, students = [], []
    for name in ("ana", "luis", "eva"):
        student = await make_user(client, f"{name}@ues.edu.sv", name.title())
        created = await client.post(
            "/applications", headers=student, json={"publication_id": job}
        )
        body = created.json()
        left = datetime.fromisoformat(body["respond_by"]) - datetime.now(UTC)
        assert timedelta(days=2, hours=23) < left <= timedelta(days=3)
        ids.append(body["id"])
        students.append(student)

    async def change(application_id, status):
        response = await client.patch(
            f"/applications/{application_id}",
            headers=company,
            json={"status": status},
        )
        return response.json()

    async def rate():
        profile = await client.get(f"/profiles/{company_id}", headers=students[0])
        return profile.json()["response_rate"]

    # Verla no es responder; descartar sí (y solo cuenta la primera vez).
    assert (await change(ids[0], "reviewed"))["responded_at"] is None
    first = (await change(ids[0], "rejected"))["responded_at"]
    assert first is not None
    assert (await change(ids[0], "interview"))["responded_at"] == first

    # Escribirle también es responder, aunque ya la hubieran revisado.
    await change(ids[1], "reviewed")
    await client.post(
        f"/applications/{ids[1]}/contact", headers=company, json={"content": "Hola"}
    )
    mine = (await client.get("/applications/me", headers=students[1])).json()[0]
    assert mine["responded_at"] is not None

    # Con dos casos aún no se muestra; el tercero se vence.
    assert await rate() is None
    await _execute(
        update(Application)
        .where(Application.id == ids[2])
        .values(respond_by=datetime.now(UTC) - timedelta(hours=1))
    )
    assert await rate() == 67
    dashboard = (await client.get("/company/dashboard", headers=company)).json()
    assert dashboard["totals"]["overdue"] == 1

    # Responder tarde quita el pendiente, pero no cuenta como a tiempo.
    await change(ids[2], "interview")
    assert await rate() == 67
    dashboard = (await client.get("/company/dashboard", headers=company)).json()
    assert dashboard["totals"]["overdue"] == 0
