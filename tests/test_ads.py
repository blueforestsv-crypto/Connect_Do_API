"""Campañas de anuncios: creación, revisión, entrega, presupuesto y métricas."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import Depends
from sqlalchemy import update

from app.api.dependencies import get_current_user
from app.api.routes import safety
from app.api.routes.ads import CampaignIn
from app.main import app
from app.models.ads import AdDailyStat
from tests.test_offer_match import _execute
from tests.test_people_and_applications import make_job, me_id
from tests.test_publication_interactions import make_user


def _ends(days: int = 7) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


@pytest.fixture
def as_admin():
    async def admin(user=Depends(get_current_user)):
        user.role = "admin"
        return user

    app.dependency_overrides[safety.require_admin] = admin
    yield
    app.dependency_overrides.pop(safety.require_admin, None)


async def _student(client, name, **profile):
    headers = await make_user(client, f"{name.lower()}@ues.edu.sv", name)
    await client.patch("/profiles/me", headers=headers, json={"bio": "Hola", **profile})
    return headers


async def _campaign(client, company, job, **extra):
    body = {
        "name": "Talento joven",
        "objective": "applications",
        "publication_id": job,
        "budget_cents": 300,
        "ends_at": _ends(),
        **extra,
    }
    return await client.post("/ads/campaigns", headers=company, json=body)


async def _approve(client, campaign_id, headers, approved=True, reason=None):
    response = await client.post(
        f"/admin/ads/{campaign_id}/review",
        headers=headers,
        json={"approved": approved, "reason": reason},
    )
    assert response.status_code == 204, response.text


async def _served(client, headers, placement="feed"):
    response = await client.get(
        f"/ads/serve?placement={placement}&limit=5", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


# Sin base de datos ------------------------------------------------------------
@pytest.mark.parametrize(
    "bad",
    [
        {"budget_cents": 50},
        {"ends_at": (datetime.now(UTC) - timedelta(days=1)).isoformat()},
        {"ends_at": (datetime.now(UTC) + timedelta(days=120)).isoformat()},
        {"placements": []},
        {"objective": "likes"},
        {"name": "  "},
    ],
)
def test_campanas_invalidas(bad):
    base = {
        "name": "X",
        "objective": "reach",
        "publication_id": "00000000-0000-0000-0000-000000000001",
        "budget_cents": 300,
        "ends_at": _ends(),
    }
    with pytest.raises(ValueError):
        CampaignIn(**{**base, **bad})


# Con base de datos ------------------------------------------------------------
async def test_flujo_completo(client, as_admin):
    company = await make_user(client, "rrhh@techsv.com", "Empresa")
    job = await make_job(client, company)
    ana = await _student(client, "Ana", university="UES", career="Ingeniería")

    # Un estudiante no anuncia.
    assert (await _campaign(client, ana, job)).status_code == 403

    created = await _campaign(client, company, job, placements=["feed", "jobs"])
    assert created.status_code == 201, created.text
    campaign = created.json()
    assert campaign["status"] == "in_review"
    assert campaign["placements"] == ["feed", "jobs"]

    # En revisión no se muestra.
    assert await _served(client, ana) == []
    pending = (await client.get("/admin/ads/pending", headers=ana)).json()
    assert [p["campaign"]["id"] for p in pending] == [campaign["id"]]
    assert pending[0]["company_name"] == "Empresa SV"

    await _approve(client, campaign["id"], ana)
    served = await _served(client, ana)
    assert [s["id"] for s in served] == [job]
    assert served[0]["ad"]["cta"] == "Postularme"
    assert len(await _served(client, ana, "jobs")) == 1

    # A la empresa no le salen anuncios, y sus clics no cuentan.
    assert await _served(client, company) == []
    ad_id = served[0]["ad"]["id"]
    assert (await client.post(f"/ads/{ad_id}/click", headers=ana)).status_code == 204
    await client.post(f"/ads/{ad_id}/click", headers=company)

    # Ana se postula: cuenta como resultado.
    await client.post(
        "/applications",
        headers=ana,
        json={"publication_id": job, "cover_message": "Hola"},
    )

    detail = (
        await client.get(f"/ads/campaigns/{campaign['id']}", headers=company)
    ).json()
    assert (detail["impressions"], detail["clicks"]) == (2, 1)
    assert detail["ctr"] == 50
    assert detail["spend_cents"] == pytest.approx(0.4)
    assert detail["daily"][0]["impressions"] == 2

    billing = (await client.get("/ads/billing", headers=company)).json()
    assert billing["test_phase"] is True
    assert billing["total_cents"] == pytest.approx(0.4)
    assert billing["campaigns"][0]["name"] == "Talento joven"

    # La empresa recibió el aviso de aprobación.
    notes = (await client.get("/notifications", headers=company)).json()
    assert any("aprobada" in n["message"] for n in notes)

    # Ya se mostró: no se borra, se termina.
    assert (
        await client.delete(f"/ads/campaigns/{campaign['id']}", headers=company)
    ).status_code == 400
    ended = await client.patch(
        f"/ads/campaigns/{campaign['id']}", headers=company, json={"action": "end"}
    )
    assert ended.json()["status"] == "ended"
    assert await _served(client, ana) == []


async def test_publico_pausa_y_presupuesto(client, as_admin):
    company = await make_user(client, "rrhh@techsv.com", "Empresa")
    job = await make_job(client, company)
    ana = await _student(client, "Ana", university="UES", career="Ingeniería")
    luis = await _student(client, "Luis", university="UCA", career="Derecho")

    estimate = await client.get(
        "/ads/audience-estimate?universities=ues", headers=company
    )
    assert estimate.json()["people"] == 1
    assert "UCA" in estimate.json()["universities"]

    campaign = (
        await _campaign(client, company, job, audience={"universities": ["ues"]})
    ).json()
    await _approve(client, campaign["id"], ana)
    assert len(await _served(client, ana)) == 1
    assert await _served(client, luis) == []

    # Pausada no se muestra; reanudada sí.
    url = f"/ads/campaigns/{campaign['id']}"
    await client.patch(url, headers=company, json={"action": "pause"})
    assert await _served(client, ana) == []
    await client.patch(url, headers=company, json={"action": "resume"})
    assert len(await _served(client, ana)) == 1

    # Presupuesto de hoy agotado: deja de mostrarse.
    await _execute(update(AdDailyStat).values(spend_millicents=300_000))
    assert await _served(client, ana) == []

    # Cambiar el presupuesto la manda a revisión otra vez.
    changed = await client.patch(url, headers=company, json={"budget_cents": 500})
    assert changed.json()["status"] == "in_review"
    assert await _served(client, ana) == []


async def test_reglas(client, as_admin):
    company = await make_user(client, "rrhh@techsv.com", "Empresa")
    job = await make_job(client, company)
    other = await make_user(client, "rrhh@otra.com", "Otra")
    other_job = await make_job(client, other)
    ana = await _student(client, "Ana")

    # No se promociona lo ajeno.
    assert (await _campaign(client, company, other_job)).status_code == 404
    # En Empleos solo ofertas con objetivo Postulaciones.
    reach = await _campaign(
        client, company, job, objective="reach", placements=["jobs"]
    )
    assert reach.status_code == 400

    campaign = (await _campaign(client, company, job)).json()
    url = f"/ads/campaigns/{campaign['id']}"
    # Otra empresa no la ve.
    assert (await client.get(url, headers=other)).status_code == 404
    assert (await client.get("/ads/campaigns", headers=other)).json() == []
    assert [
        c["id"] for c in (await client.get("/ads/campaigns", headers=company)).json()
    ] == [campaign["id"]]

    # Rechazada: lleva el motivo.
    await _approve(client, campaign["id"], ana, approved=False, reason="Texto engañoso")
    rejected = (await client.get(url, headers=company)).json()
    assert (rejected["status"], rejected["review_note"]) == (
        "rejected",
        "Texto engañoso",
    )

    # Nunca se mostró: se puede borrar.
    assert (await client.delete(url, headers=company)).status_code == 204

    # Una oferta cerrada no consigue postulaciones.
    await client.patch(
        f"/publications/{job}/close", headers=company, json={"closed": True}
    )
    assert (await _campaign(client, company, job)).status_code == 400
    assert await me_id(client, company)
