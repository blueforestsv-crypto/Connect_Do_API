"""La del día, ranking de universidades y recordatorios de entrevistas."""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select

from app.api.routes import daily
from app.core.daily_questions import QUESTIONS, question_for
from app.db.session import get_db_session
from app.main import app
from app.models.daily import DailyAnswer
from app.models.notification import Notification
from app.services.reminder_service import send_interview_reminders
from tests.test_interviews import _answer, _propose, _setup
from tests.test_people_and_applications import make_job
from tests.test_publication_interactions import make_user
from tests.test_suggestions import _connect
from tests.test_people_and_applications import me_id


async def _with_session(fn):
    factory = app.dependency_overrides.get(get_db_session, get_db_session)
    generator = factory()
    session = await anext(generator)
    try:
        return await fn(session)
    finally:
        await generator.aclose()


async def _student(client, name, university=None):
    headers = await make_user(client, f"{name.lower()}@x.edu.sv", name)
    await client.patch(
        "/profiles/me", headers=headers, json={"bio": "Hola", "university": university}
    )
    return headers


def _set_day(monkeypatch, day: date):
    monkeypatch.setattr(daily, "today", lambda: day)


# Sin base de datos ------------------------------------------------------------
def test_cada_dia_tiene_su_pregunta():
    assert all(2 <= len(options) <= 4 for _, options in QUESTIONS)
    monday = date(2026, 12, 7)
    assert question_for(monday) != question_for(monday + timedelta(days=1))
    assert question_for(monday) == question_for(monday + timedelta(days=len(QUESTIONS)))


# La del día -------------------------------------------------------------------
async def test_responder_y_rachas(client, monkeypatch):
    ana = await _student(client, "Ana")
    luis = await _student(client, "Luis")
    await _connect(client, ana, luis, await me_id(client, luis))
    day = date(2026, 12, 7)
    _set_day(monkeypatch, day)

    first = (await client.get("/daily", headers=ana)).json()
    assert first["my_answer"] is None and first["results"] is None
    assert first["streak"] == {"current": 0, "best": 0, "at_risk": False}

    await client.post("/daily/answer", headers=luis, json={"option": 1})
    answered = (
        await client.post("/daily/answer", headers=ana, json={"option": 0})
    ).json()
    assert answered["my_answer"] == 0
    assert answered["results"][:2] == [1, 1] and answered["total"] == 2
    assert [(f["name"], f["option"]) for f in answered["friends"]] == [
        ("Luis Prueba", 1)
    ]
    assert answered["streak"]["current"] == 1

    # Una sola vez al día, y opciones que existen.
    again = await client.post("/daily/answer", headers=ana, json={"option": 1})
    assert again.status_code == 409
    _set_day(monkeypatch, day + timedelta(days=1))
    assert (
        await client.post("/daily/answer", headers=ana, json={"option": 9})
    ).status_code == 400

    # Al día siguiente la racha está en riesgo; al responder sube.
    risk = (await client.get("/daily", headers=ana)).json()
    assert risk["streak"] == {"current": 1, "best": 1, "at_risk": True}
    await client.post("/daily/answer", headers=ana, json={"option": 0})
    assert (await client.get("/daily", headers=ana)).json()["streak"]["current"] == 2

    # Si se salta un día, vuelve a empezar (pero se guarda la mejor).
    _set_day(monkeypatch, day + timedelta(days=4))
    assert (await client.get("/daily", headers=ana)).json()["streak"]["current"] == 0
    after = (
        await client.post("/daily/answer", headers=ana, json={"option": 0})
    ).json()["streak"]
    assert (after["current"], after["best"]) == (1, 2)

    # Las respuestas viejas se borran.
    _set_day(monkeypatch, day + timedelta(days=12))
    await _with_session(daily.delete_old_answers)
    days = await _with_session(lambda s: s.execute(select(DailyAnswer.day).distinct()))
    assert sorted(d for (d,) in days.all()) == [day + timedelta(days=4)]


async def test_las_empresas_no_responden(client):
    company = await make_user(client, "rrhh@techsv.com", "Empresa")
    await make_job(client, company)
    assert (await client.get("/daily", headers=company)).status_code == 403


# Ranking ----------------------------------------------------------------------
async def test_ranking_de_universidades(client, monkeypatch):
    _set_day(monkeypatch, datetime.now(daily.SV).date())
    ana = await _student(client, "Ana", "UES")
    eva = await _student(client, "Eva", " ues ")
    luis = await _student(client, "Luis", "UCA")
    await _student(client, "Sin", None)

    await client.post("/daily/answer", headers=ana, json={"option": 0})
    await client.post("/daily/answer", headers=eva, json={"option": 0})
    created = await client.post(
        "/publications",
        headers=luis,
        json={
            "type": "general",
            "title": "Hola",
            "description": "Hola a todos en la UCA",
            "visibility": "public",
        },
    )
    assert created.status_code == 201, created.text

    ranking = (await client.get("/rankings/universities", headers=ana)).json()
    assert [
        (e["university"], e["points"], e["students"]) for e in ranking["entries"]
    ] == [
        ("UCA", 3, 1),
        ("UES", 2, 2),
    ]
    assert ranking["mine"]["rank"] == 2
    assert ranking["mine"]["my_points"] == 1


# Recordatorios ----------------------------------------------------------------
async def test_recordatorios_de_entrevista(client):
    company, _, ana, application = await _setup(client)
    starts = (datetime.now(UTC) + timedelta(hours=20)).replace(second=0, microsecond=0)
    await _propose(client, company, application, starts.isoformat())
    confirmed = await _answer(client, ana, application, slot=starts.isoformat())
    assert confirmed.status_code == 200, confirmed.text

    async def remind(now):
        return await _with_session(lambda s: send_interview_reminders(s, now=now))

    async def reminders(headers):
        notes = (await client.get("/notifications", headers=headers)).json()
        return [
            n["message"] for n in notes if n["title"] == "Recordatorio de entrevista"
        ]

    now = datetime.now(UTC)
    assert await remind(now) == 1
    assert await remind(now) == 0  # no repite
    assert len(await reminders(ana)) == 1 and len(await reminders(company)) == 1

    # Una hora antes, el segundo.
    assert await remind(starts - timedelta(minutes=55)) == 1
    assert await remind(starts - timedelta(minutes=50)) == 0
    messages = await reminders(ana)
    assert len(messages) == 2
    assert any("muy pronto" in m for m in messages)

    notes = await _with_session(
        lambda s: s.execute(
            select(Notification.type).where(
                Notification.title == "Recordatorio de entrevista"
            )
        )
    )
    assert sorted(t for (t,) in notes.all()) == [
        "application_new",
        "application_new",
        "application_status",
        "application_status",
    ]
