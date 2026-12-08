"""Personas que quizá conozcas."""

from tests.test_people_and_applications import me_id
from tests.test_publication_interactions import make_user


async def _user(client, name, **profile):
    headers = await make_user(client, f"{name.lower()}@ues.edu.sv", name)
    await client.patch("/profiles/me", headers=headers, json={"bio": "Hola", **profile})
    return headers, await me_id(client, headers)


async def _request(client, sender, receiver_id):
    response = await client.post(f"/contacts/requests/{receiver_id}", headers=sender)
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _connect(client, sender, receiver, receiver_id):
    request = await _request(client, sender, receiver_id)
    await client.post(f"/contacts/requests/{request}/accept", headers=receiver)


async def _suggested(client, headers):
    response = await client.get("/people/suggestions", headers=headers)
    assert response.status_code == 200, response.text
    return [(p["name"].split()[0], p["reason"]) for p in response.json()]


async def test_orden_y_motivos(client):
    ana, ana_id = await _user(client, "Ana", career="Derecho", university="UES")
    luis, luis_id = await _user(client, "Luis")
    eva, eva_id = await _user(client, "Eva")
    await _connect(client, ana, luis, luis_id)
    await _connect(client, eva, ana, ana_id)

    # Amiga de dos contactos, amigo de uno, misma carrera, misma universidad.
    rosa, rosa_id = await _user(client, "Rosa")
    await _connect(client, rosa, luis, luis_id)
    await _connect(client, rosa, eva, eva_id)
    juan, _ = await _user(client, "Juan")
    await _connect(client, juan, luis, luis_id)
    await _user(client, "Caro", career="Derecho")
    await _user(client, "Uma", university="UES")
    await _user(client, "Nuevo")
    # Estos no salen.
    await _user(client, "Privado", is_private=True)
    empresa, _ = await _user(client, "Empresa")
    await client.put(
        "/auth/account-type",
        headers=empresa,
        json={"account_type": "company", "company_name": "Empresa SV"},
    )

    assert await _suggested(client, ana) == [
        ("Rosa", "2 contactos en común"),
        ("Juan", "1 contacto en común"),
        ("Caro", "Misma carrera"),
        ("Uma", "También de UES"),
        ("Nuevo", None),
    ]
    assert await _suggested(client, empresa) == []


async def test_no_se_insiste(client):
    ana, ana_id = await _user(client, "Ana")
    _, luis_id = await _user(client, "Luis")
    eva, eva_id = await _user(client, "Eva")
    rosa, rosa_id = await _user(client, "Rosa")
    _, juan_id = await _user(client, "Juan")
    caro, caro_id = await _user(client, "Caro")

    await _request(client, ana, luis_id)  # enviada
    await _request(client, eva, ana_id)  # recibida
    rejected = await _request(client, ana, rosa_id)
    await client.post(f"/contacts/requests/{rejected}/reject", headers=rosa)
    await client.post(f"/users/{juan_id}/follow", headers=ana)
    await client.post(f"/users/{ana_id}/follow", headers=caro)
    assert await _suggested(client, ana) == [("Caro", "Te sigue")]

    blocked = await client.post(f"/users/{caro_id}/block", headers=ana)
    assert blocked.status_code < 300, blocked.text
    assert await _suggested(client, ana) == []
