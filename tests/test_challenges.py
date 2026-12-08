"""Retos de empresas."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from app.api.routes.challenges import SubmissionIn
from app.models.publication import Publication
from app.services import media_service
from tests.test_offer_match import _execute
from tests.test_people_and_applications import make_job, me_id
from tests.test_publication_interactions import make_user

WORK = {"text": "Mi propuesta para el logo de la bebida.", "link": "behance.net/ana"}
CHALLENGE = {
    "type": "challenge",
    "title": "Diseña nuestro logo",
    "description": "Necesitamos un logo fresco para una bebida.",
    "challenge_days": 7,
    "prize": "$100 y una entrevista",
    "skills": ["Illustrator"],
}


# Sin base de datos ------------------------------------------------------------
@pytest.mark.parametrize(
    "link", ["javascript://x.com", "no es un enlace", "http://", "localhost"]
)
def test_enlaces_invalidos(link):
    with pytest.raises(ValueError):
        SubmissionIn(text=WORK["text"], link=link)


def test_enlace_sin_https_se_completa():
    assert SubmissionIn(**WORK).link == "https://behance.net/ana"


def test_solo_se_borran_archivos_propios():
    me, other = uuid.uuid4(), uuid.uuid4()
    base = "https://res.cloudinary.com/connectdo/image/upload/v1/connect_do/post"
    mine = f"{base}/{me}/foto.jpg"
    fake = f"{base}/{other}/connect_do/post/{me}/foto.jpg"
    urls = [mine, f"{base}/{other}/foto.jpg", fake, f"{base}/{me}/../{other}/f.jpg"]
    assert media_service.owned(urls, me) == [mine]


# Con base de datos ------------------------------------------------------------
async def _company(client, email="rrhh@techsv.com"):
    company = await make_user(client, email, "Empresa")
    await make_job(client, company)  # pasa la cuenta a empresa
    return company


async def _challenge(client, company, **extra) -> str:
    response = await client.post(
        "/publications", headers=company, json={**CHALLENGE, **extra}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _end(challenge_id: str) -> None:
    await _execute(
        update(Publication)
        .where(Publication.id == challenge_id)
        .values(deadline_at=datetime.now(UTC) - timedelta(minutes=1))
    )


async def _send(client, who, challenge_id, **extra):
    return await client.put(
        f"/challenges/{challenge_id}/submission", headers=who, json={**WORK, **extra}
    )


async def _notices(client, who) -> list[str]:
    items = (await client.get("/notifications", headers=who)).json()
    return [n["title"] for n in items if n["type"] == "challenge"]


async def test_publicar_un_reto(client):
    company = await _company(client)
    ana = await make_user(client, "ana@ues.edu.sv", "Ana")
    await client.post(f"/users/{await me_id(client, company)}/follow", headers=ana)

    # Solo empresas, y siempre con duración.
    denied = await client.post("/publications", headers=ana, json=CHALLENGE)
    assert denied.status_code == 403
    no_days = {k: v for k, v in CHALLENGE.items() if k != "challenge_days"}
    invalid = await client.post("/publications", headers=company, json=no_days)
    assert invalid.status_code == 422

    challenge = await _challenge(client, company, visibility="private")
    seen = (await client.get("/publications?type=challenge", headers=ana)).json()
    assert [p["id"] for p in seen] == [challenge]
    assert seen[0]["prize"] == CHALLENGE["prize"]
    assert seen[0]["match"]["percent"] == 0
    left = datetime.fromisoformat(seen[0]["deadline_at"]) - datetime.now(UTC)
    assert timedelta(days=6, hours=23) < left <= timedelta(days=7)
    # Se avisa a quienes siguen a la empresa.
    assert await _notices(client, ana) == ["Nuevo reto"]

    # No es una vacante ni cambia de tipo.
    applied = await client.post(
        "/applications", headers=ana, json={"publication_id": challenge}
    )
    assert applied.status_code == 400
    edited = await client.patch(
        f"/publications/{challenge}",
        headers=company,
        json={"type": "general", "visibility": "private"},
    )
    assert edited.json()["type"] == "challenge"
    assert edited.json()["visibility"] == "public"
    assert edited.json()["skills"] == ["Illustrator"]


async def test_una_publicacion_no_se_vuelve_reto(client):
    company = await _company(client)
    job = await make_job(client, company)
    edited = await client.patch(
        f"/publications/{job}", headers=company, json={"type": "challenge"}
    )
    assert edited.json()["type"] == "job"
    assert (await client.get(f"/challenges/{job}", headers=company)).status_code == 404


async def test_participar(client):
    company = await _company(client)
    other = await _company(client, "otra@empresa.com")
    ana = await make_user(client, "ana@ues.edu.sv", "Ana")
    luis = await make_user(client, "luis@ues.edu.sv", "Luis")
    challenge = await _challenge(client, company)
    url = f"/challenges/{challenge}"

    sent = await _send(client, ana, challenge)
    assert sent.status_code == 200, sent.text
    # Corregirlo no lo duplica ni vuelve a avisar.
    again = await _send(client, ana, challenge, text="Una propuesta mucho mejor.")
    assert again.json()["id"] == sent.json()["id"]
    assert await _notices(client, company) == ["Nuevo participante"]

    for bad in ({"text": "corto"}, {"link": "javascript:alert(1)"}):
        assert (await _send(client, ana, challenge, **bad)).status_code == 422
    assert (await _send(client, other, challenge)).status_code == 403

    # El trabajo solo lo ven quien lo mandó y la empresa.
    detail = (await client.get(url, headers=ana)).json()
    assert detail["my_submission"]["text"] == "Una propuesta mucho mejor."
    assert detail["publication"]["participating"] is True
    detail = (await client.get(url, headers=luis)).json()
    assert detail["my_submission"] is None
    assert detail["winners"] == []
    assert detail["publication"]["participants_count"] == 1
    for nosy in (luis, ana, other):
        response = await client.get(f"{url}/submissions", headers=nosy)
        assert response.status_code == 403
    works = (await client.get(f"{url}/submissions", headers=company)).json()
    assert [w["student_name"] for w in works] == ["Ana Prueba"]

    # Retirarse a tiempo.
    gone = await client.delete(f"{url}/submission", headers=ana)
    assert gone.status_code == 204
    assert (await client.get(f"{url}/submissions", headers=company)).json() == []


async def test_elegir_ganadores(client):
    company = await _company(client)
    ana = await make_user(client, "ana@ues.edu.sv", "Ana")
    luis = await make_user(client, "luis@ues.edu.sv", "Luis")
    challenge = await _challenge(client, company)
    url = f"/challenges/{challenge}"
    work = (await _send(client, ana, challenge)).json()["id"]
    await _send(client, luis, challenge)

    async def finish(who, *winners):
        return await client.post(
            f"{url}/finish", headers=who, json={"winner_ids": list(winners)}
        )

    # Antes del plazo no: sería injusto con quien aún trabaja.
    assert (await finish(company, work)).status_code == 400
    await _end(challenge)
    assert (await _send(client, ana, challenge)).status_code == 400
    late = await client.delete(f"{url}/submission", headers=ana)
    assert late.status_code == 400

    assert (await finish(ana, work)).status_code == 403
    assert (await finish(company, str(uuid.uuid4()))).status_code == 400
    too_many = [str(uuid.uuid4()) for _ in range(4)]
    assert (await finish(company, *too_many)).status_code == 422

    done = await finish(company, work)
    assert done.status_code == 200, done.text
    assert done.json()["publication"]["is_closed"] is True
    # El resultado no cambia después.
    assert (await finish(company)).status_code == 400

    # El trabajo ganador es público; el otro no.
    winners = (await client.get(url, headers=luis)).json()["winners"]
    assert [w["student_name"] for w in winners] == ["Ana Prueba"]
    assert (await _notices(client, ana))[0] == "¡Ganaste el reto!"
    assert (await _notices(client, luis))[0] == "El reto terminó"

    async def badges(who):
        user_id = await me_id(client, who)
        profile = await client.get(f"/profiles/{user_id}", headers=luis)
        return profile.json()["badges"]

    assert await badges(luis) == []
    (badge,) = await badges(ana)
    assert (badge["title"], badge["company"]) == ("Diseña nuestro logo", "Empresa SV")

    # La insignia queda aunque la empresa borre el reto.
    await client.delete(f"/publications/{challenge}", headers=company)
    assert len(await badges(ana)) == 1
    export = (await client.get("/auth/account/export", headers=ana)).json()
    assert export["challenge_submissions"][0]["won"] is True


async def test_reto_desierto(client):
    company = await _company(client)
    challenge = await _challenge(client, company)
    await _end(challenge)
    done = await client.post(
        f"/challenges/{challenge}/finish", headers=company, json={"winner_ids": []}
    )
    assert done.status_code == 200
    assert done.json()["winners"] == []


async def test_clasificar_trabajos(client):
    company = await _company(client)
    other = await _company(client, "otra@empresa.com")
    ana = await make_user(client, "ana@ues.edu.sv", "Ana")
    challenge = await _challenge(client, company)
    url = f"/challenges/{challenge}"
    work = (await _send(client, ana, challenge)).json()["id"]

    async def classify(who, pile, submission=work):
        return await client.patch(
            f"{url}/submissions/{submission}", headers=who, json={"pile": pile}
        )

    async def pile():
        return (await client.get(f"{url}/submissions", headers=company)).json()[0][
            "pile"
        ]

    assert await pile() is None
    assert (await classify(company, "finalist")).json()["pile"] == "finalist"
    assert await pile() == "finalist"
    for nosy in (ana, other):
        assert (await classify(nosy, "no")).status_code == 403
    assert (await classify(company, "genial")).status_code == 422
    missing = await classify(company, "no", str(uuid.uuid4()))
    assert missing.status_code == 404

    # El estudiante no se entera de cómo lo clasificaron.
    detail = (await client.get(url, headers=ana)).json()
    assert "pile" not in detail["my_submission"]
    # Si lo corrige, vuelve a quedar sin revisar.
    assert "pile" not in (await _send(client, ana, challenge)).json()
    assert await pile() is None

    # Aviso en el panel y cierre.
    async def to_judge():
        dashboard = await client.get("/company/dashboard", headers=company)
        return dashboard.json()["totals"]["challenges_to_judge"]

    assert await to_judge() == 0
    await _end(challenge)
    assert await to_judge() == 1
    await client.post(f"{url}/finish", headers=company, json={"winner_ids": [work]})
    assert await to_judge() == 0
    assert (await classify(company, "no")).status_code == 400


async def test_la_empresa_puede_escribir_a_quien_participa(client):
    company = await _company(client)
    other = await _company(client, "otra@empresa.com")
    ana = await make_user(client, "ana@ues.edu.sv", "Ana")
    challenge = await _challenge(client, company)
    ana_id = await me_id(client, ana)

    async def write(who):
        response = await client.post(
            f"/chats/{ana_id}/messages", headers=who, json={"content": "¡Nos gustó!"}
        )
        return response.status_code

    assert await write(company) == 403
    await _send(client, ana, challenge)
    assert await write(other) == 403
    assert await write(company) in (200, 201)
