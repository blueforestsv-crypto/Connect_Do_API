"""Cuenta de empresa: cerrar ofertas, no postularse, perfil, panel y talento.
Lo de base de datos requiere TEST_DATABASE_URL (ver conftest.py)."""

import pytest

from app.api.routes.professional import AccountTypeUpdate
from tests.test_people_and_applications import make_job, me_id
from tests.test_publication_interactions import make_user


# Sin base de datos ------------------------------------------------------------
def test_sitio_web_de_la_empresa():
    data = AccountTypeUpdate(
        account_type="company", company_name="Tech SV", company_website="techsv.com"
    )
    assert data.company_website == "https://techsv.com"
    with pytest.raises(ValueError):
        AccountTypeUpdate(
            account_type="company", company_name="Tech SV", company_website="no web"
        )


# Con base de datos ------------------------------------------------------------
async def _company_and_student(client):
    company = await make_user(client, "rrhh@techsv.com", "Empresa")
    ana = await make_user(client, "ana@ues.edu.sv", "Ana")
    job = await make_job(client, company)  # pasa la cuenta a empresa
    return company, ana, job


async def test_cerrar_oferta_y_postular(client):
    company, ana, job = await _company_and_student(client)

    # Una empresa no se postula.
    other = await make_user(client, "otra@empresa.com", "Otra")
    await client.put(
        "/auth/account-type",
        headers=other,
        json={"account_type": "company", "company_name": "Otra SA"},
    )
    denied = await client.post(
        "/applications", headers=other, json={"publication_id": job}
    )
    assert denied.status_code == 403

    # Solo la autora cierra la oferta.
    assert (
        await client.patch(
            f"/publications/{job}/close", headers=ana, json={"closed": True}
        )
    ).status_code == 403
    closed = await client.patch(
        f"/publications/{job}/close", headers=company, json={"closed": True}
    )
    assert closed.json()["is_closed"] is True

    # Cerrada: no sale en Empleos ni recibe postulaciones…
    jobs = (await client.get("/publications?opportunities=true", headers=ana)).json()
    assert job not in [p["id"] for p in jobs]
    late = await client.post("/applications", headers=ana, json={"publication_id": job})
    assert late.status_code == 400
    # …pero la empresa sí la ve si la pide.
    company_id = await me_id(client, company)
    mine = (
        await client.get(
            f"/publications?opportunities=true&include_closed=true&author={company_id}",
            headers=company,
        )
    ).json()
    assert [p["id"] for p in mine] == [job]

    reopened = await client.patch(
        f"/publications/{job}/close", headers=company, json={"closed": False}
    )
    assert reopened.json()["is_closed"] is False
    ok = await client.post("/applications", headers=ana, json={"publication_id": job})
    assert ok.status_code == 201


async def test_perfil_publico_de_empresa(client):
    company, ana, job = await _company_and_student(client)
    await client.put(
        "/auth/account-type",
        headers=company,
        json={
            "account_type": "company",
            "company_name": "Tech SV",
            "company_website": "techsv.com",
            "company_location": "San Salvador",
        },
    )
    company_id = await me_id(client, company)
    profile = (await client.get(f"/profiles/{company_id}", headers=ana)).json()
    assert profile["company_website"] == "https://techsv.com"
    assert profile["company_location"] == "San Salvador"
    assert profile["open_jobs_count"] == 1
    assert profile["has_cv"] is False
    assert profile["skill_details"] == []


async def test_panel_de_empresa(client):
    company, ana, job = await _company_and_student(client)
    luis = await make_user(client, "luis@ues.edu.sv", "Luis")
    first = await client.post(
        "/applications", headers=ana, json={"publication_id": job}
    )
    await client.post("/applications", headers=luis, json={"publication_id": job})
    await client.patch(
        f"/applications/{first.json()['id']}",
        headers=company,
        json={"status": "interview"},
    )

    # Un estudiante no tiene panel.
    assert (await client.get("/company/dashboard", headers=ana)).status_code == 403

    data = (await client.get("/company/dashboard", headers=company)).json()
    assert data["totals"]["open_offers"] == 1
    assert data["totals"]["applicants"] == 2
    assert data["totals"]["new_last_7_days"] == 2
    assert data["totals"]["by_status"]["interview"] == 1
    assert data["totals"]["by_status"]["new"] == 1
    offer = data["offers"][0]
    assert (offer["applicants"], offer["new_applicants"]) == (2, 1)
    assert len(data["recent"]) == 2

    # Postulaciones filtradas por oferta y estado.
    filtered = (
        await client.get(
            f"/applications/received?publication_id={job}&status=interview",
            headers=company,
        )
    ).json()
    assert [a["id"] for a in filtered] == [first.json()["id"]]


async def test_buscar_talento(client):
    company, ana, job = await _company_and_student(client)
    await client.patch(
        "/profiles/me",
        headers=ana,
        json={"career": "Ingeniería de Sistemas", "skills": ["Flutter", "Python"]},
    )
    luis = await make_user(client, "luis@ues.edu.sv", "Luis")
    await client.patch("/profiles/me", headers=luis, json={"career": "Medicina"})

    assert (await client.get("/company/talent", headers=ana)).status_code == 403

    by_skill = (
        await client.get("/company/talent?skill=flutter", headers=company)
    ).json()
    assert [t["name"] for t in by_skill] == ["Ana Prueba"]
    by_career = (
        await client.get("/company/talent?career=medicina", headers=company)
    ).json()
    assert [t["name"] for t in by_career] == ["Luis Prueba"]
    # Las empresas no salen como talento.
    everyone = (await client.get("/company/talent", headers=company)).json()
    assert "Empresa SV" not in [t["name"] for t in everyone]


async def test_contactar_no_retrocede_la_etapa(client):
    company, ana, job = await _company_and_student(client)
    application = (
        await client.post("/applications", headers=ana, json={"publication_id": job})
    ).json()

    await client.post(
        f"/applications/{application['id']}/contact",
        headers=company,
        json={"content": "Hola Ana"},
    )
    received = (await client.get("/applications/received", headers=company)).json()
    assert received[0]["status"] == "contacted"

    await client.patch(
        f"/applications/{application['id']}",
        headers=company,
        json={"status": "interview"},
    )
    await client.post(
        f"/applications/{application['id']}/contact",
        headers=company,
        json={"content": "Te esperamos el lunes"},
    )
    received = (await client.get("/applications/received", headers=company)).json()
    assert received[0]["status"] == "interview"


async def test_consultar_tipo_de_cuenta_y_verificacion(client):
    company, ana, job = await _company_and_student(client)
    before = (await client.get("/auth/account-type", headers=company)).json()
    assert before == {
        "account_type": "company",
        "company_verified": False,
        "verification_requested": False,
    }
    # Pide descripción, sitio web y logo.
    incomplete = await client.post("/companies/verification-request", headers=company)
    assert incomplete.status_code == 400
    assert "sitio web" in incomplete.json()["detail"]
    await client.put(
        "/auth/account-type",
        headers=company,
        json={
            "account_type": "company",
            "company_name": "Empresa SV",
            "company_website": "empresa.com",
        },
    )
    await client.patch(
        "/profiles/me",
        headers=company,
        json={
            "bio": "Hacemos software",
            "profile_image_base64": "https://res.cloudinary.com/x/logo.png",
        },
    )
    ok = await client.post("/companies/verification-request", headers=company)
    assert ok.status_code == 200, ok.text
    after = (await client.get("/auth/account-type", headers=company)).json()
    assert after["verification_requested"] is True
    assert (await client.get("/auth/account-type", headers=ana)).json()[
        "account_type"
    ] == "student"


async def test_empresas_no_se_conectan_solo_se_siguen(client):
    company, ana, _ = await _company_and_student(client)
    company_id = await me_id(client, company)
    ana_id = await me_id(client, ana)

    # Ni la persona a la empresa ni la empresa a la persona.
    to_company = await client.post(f"/contacts/requests/{company_id}", headers=ana)
    assert to_company.status_code == 400
    assert "solo se siguen" in to_company.json()["detail"]
    from_company = await client.post(f"/contacts/requests/{ana_id}", headers=company)
    assert from_company.status_code == 400

    # Seguirla sí se puede.
    followed = await client.post(f"/users/{company_id}/follow", headers=ana)
    assert followed.status_code in (200, 201, 204)

    # La búsqueda dice que es empresa (la app muestra "Ver página").
    found = (await client.get("/contacts/users/search?q=Empresa", headers=ana)).json()
    assert [u["account_type"] for u in found if u["id"] == company_id] == ["company"]


async def test_pasar_a_empresa_convierte_contactos_en_seguidores(client):
    ana = await make_user(client, "ana@ues.edu.sv", "Ana")
    luis = await make_user(client, "luis@ues.edu.sv", "Luis")
    eva = await make_user(client, "eva@ues.edu.sv", "Eva")
    ana_id = await me_id(client, ana)

    # Luis es contacto de Ana; Eva le mandó una solicitud pendiente.
    sent = await client.post(f"/contacts/requests/{ana_id}", headers=luis)
    accepted = await client.post(
        f"/contacts/requests/{sent.json()['id']}/accept", headers=ana
    )
    assert accepted.status_code == 200
    pending = await client.post(f"/contacts/requests/{ana_id}", headers=eva)
    assert pending.status_code == 201

    # Ana pasa a ser empresa.
    converted = await client.put(
        "/auth/account-type",
        headers=ana,
        json={"account_type": "company", "company_name": "Ana Studio"},
    )
    assert converted.status_code == 200

    # Ya no hay conexión, y los dos la siguen.
    profile = (await client.get(f"/profiles/{ana_id}", headers=luis)).json()
    assert profile["contact_status"] in (None, "none")
    assert profile["is_following"] is True
    followers = (await client.get(f"/users/{ana_id}/followers", headers=ana)).json()
    assert len(followers) == 2

    # La solicitud pendiente ya no se puede aceptar.
    late = await client.post(
        f"/contacts/requests/{pending.json()['id']}/accept", headers=ana
    )
    assert late.status_code in (400, 409)


async def test_empresas_separadas_de_las_personas(client):
    company, ana, _ = await _company_and_student(client)
    luis = await make_user(client, "luis@ues.edu.sv", "Luis")
    company_id, luis_id = await me_id(client, company), await me_id(client, luis)
    ana_id = await me_id(client, ana)
    for target in (company_id, luis_id):
        await client.post(f"/users/{target}/follow", headers=ana)

    async def ids(path):
        response = await client.get(path, headers=ana)
        assert response.status_code == 200, response.text
        return [person["id"] for person in response.json()]

    base = f"/users/{ana_id}/following"
    assert set(await ids(base)) == {company_id, luis_id}
    assert await ids(f"{base}?kind=people") == [luis_id]
    assert await ids(f"{base}?kind=companies") == [company_id]

    profile = (await client.get(f"/profiles/{ana_id}", headers=ana)).json()
    assert profile["following_count"] == 2
    assert profile["following_companies_count"] == 1

    # El buscador de personas no trae empresas; /companies solo trae empresas.
    people = await ids("/contacts/users/search?people_only=true")
    assert luis_id in people and company_id not in people
    pages = (await client.get("/companies", headers=ana)).json()
    assert [(p["id"], p["is_following"]) for p in pages] == [(company_id, True)]
    assert await ids("/companies?q=no-existe") == []
    # Quien no sigue a nadie también puede verlas.
    assert len((await client.get("/companies", headers=luis)).json()) == 1


async def test_app_vieja_no_borra_el_sitio_web(client):
    company = await make_user(client, "rrhh@techsv.com", "Empresa")
    base = {"account_type": "company", "company_name": "Tech SV"}
    await client.put(
        "/auth/account-type",
        headers=company,
        json={**base, "company_website": "techsv.com", "company_location": "SS"},
    )
    await client.put("/auth/account-type", headers=company, json=base)
    profile = (await client.get("/profiles/me", headers=company)).json()
    assert profile["company_website"] == "https://techsv.com"
    assert profile["company_location"] == "SS"

    # Mandarlo vacío sí lo borra.
    await client.put(
        "/auth/account-type", headers=company, json={**base, "company_website": ""}
    )
    profile = (await client.get("/profiles/me", headers=company)).json()
    assert not profile["company_website"]
