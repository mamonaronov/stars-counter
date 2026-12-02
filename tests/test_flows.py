"""End-to-end flows through the real handlers with a fake Telegram session."""

from __future__ import annotations

import re

import pytest

from database.database import Database
from tests.conftest import make_config
from tests.harness import Harness

SUPER = 1
CHIEF = 10
MARKER = 11
STUDENT = 12
GUEST = 99


@pytest.fixture
async def h(tmp_path):
    config = make_config(tmp_path)
    db = Database(config)
    await db.initialize()
    try:
        yield Harness(config, db)
    finally:
        await db.close()


async def test_verified_student_can_be_rebound_from_verification(h: Harness):
    plain = await h.repo.create_student("Иванов Иван", 2023, "2026-09-01", SUPER)
    higher = await h.repo.create_student("Админ Админович", 2023, "2026-09-01", SUPER)
    marker = await h.repo.create_student("Отмечающий Марк", 2023, "2026-09-01", SUPER)
    await h.repo.bind_telegram(plain.id, 50)
    await h.repo.bind_telegram(higher.id, 51)
    await h.repo.bind_telegram(marker.id, MARKER)
    await h.repo.set_role(higher.id, "admin")
    await h.repo.set_role(marker.id, "marker")

    await h.text(MARKER, "/start")
    await h.click(MARKER, "s:stu")
    await h.press(MARKER, "Иванов")
    assert "уже подтверждён" in h.last_text()
    assert any("Отвязать и выдать ссылку" in label for label in h.buttons())
    await h.press(MARKER, "Отвязать и выдать ссылку")
    await h.press(MARKER, "🔓 Отвязать")
    assert "start=v_" in h.last_text()
    rebound = await h.repo.get_student(plain.id)
    assert rebound.telegram_id is None
    assert rebound.role is None

    await h.click(MARKER, "s:ver")
    await h.press(MARKER, "Админ")
    assert "выше по роли" in h.last_text()
    assert not any("Отвязать и выдать ссылку" in label for label in h.buttons())
    assert (await h.repo.get_student(higher.id)).telegram_id == 51

    await h.click(MARKER, "s:ver")
    await h.press(MARKER, "Отмечающий Марк")
    assert "Себя отвязать нельзя" in h.last_text()
    assert (await h.repo.get_student(marker.id)).telegram_id == MARKER


async def test_admin_and_above_can_unlink_themselves(h: Harness):
    admin = await h.repo.create_student("Админ Админович", 2023, "2026-09-01", SUPER)
    chief = await h.repo.create_student("Главный Отмечающий", 2023, "2026-09-01", SUPER)
    own = await h.repo.create_student("Тип Ровный", 2023, "2026-09-01", SUPER)
    await h.repo.bind_telegram(admin.id, 51)
    await h.repo.bind_telegram(chief.id, 52)
    await h.repo.bind_telegram(own.id, SUPER)
    await h.repo.set_role(admin.id, "admin")
    await h.repo.set_role(chief.id, "chief_marker")

    await h.text(51, "/start")
    assert "🔗 Верификация" not in h.buttons()
    await h.click(51, "s:stu")
    await h.press(51, "Список")
    await h.press(51, "Админ")
    assert any("Отвязать и выдать ссылку" in label for label in h.buttons())

    await h.text(52, "/start")
    await h.click(52, "s:ver")
    await h.press(52, "Главный")
    assert "Себя отвязать нельзя" in h.last_text()
    assert (await h.repo.get_student(chief.id)).telegram_id == 52

    await h.text(51, "/start")
    await h.click(51, "s:ver")
    await h.press(51, "Админ")
    await h.press(51, "Отвязать и выдать ссылку")
    await h.press(51, "🔓 Отвязать")
    assert "start=v_" in h.last_text()
    rebound = await h.repo.get_student(admin.id)
    assert rebound.telegram_id is None
    assert rebound.role is None

    await h.text(SUPER, "/start")
    await h.click(SUPER, "s:ver")
    await h.press(SUPER, "Тип")
    assert "Себя отвязать нельзя" not in h.last_text()
    await h.press(SUPER, "Отвязать и выдать ссылку")
    await h.press(SUPER, "🔓 Отвязать")
    assert (await h.repo.get_student(own.id)).telegram_id is None


async def test_verification_list_marks_verified_students(h: Harness):
    bound = await h.repo.create_student("Иванов Иван", 2023, "2026-09-01", SUPER)
    await h.repo.bind_telegram(bound.id, 50)
    await h.repo.create_student("Петров Пётр", 2023, "2026-09-01", SUPER)
    await h.click(SUPER, "s:stu")
    await h.press(SUPER, "Список")
    buttons = h.buttons()
    assert buttons["✅ Иванов Иван"] == f"pk:stu:{bound.id}"
    assert "Петров Пётр" in buttons
    assert "✅ Петров Пётр" not in buttons


async def verify(h: Harness, student_name_part: str, user_id: int) -> None:
    """Superadmin issues a link, the user follows it."""
    await h.click(SUPER, "s:ver")
    await h.press(SUPER, student_name_part)
    match = re.search(r"start=v_([\w-]+)", h.last_text())
    assert match, h.last_text()
    await h.text(user_id, f"/start v_{match.group(1)}")
    assert "Вы подтверждены" in h.session.messages_to(user_id)[-2]


async def test_bot_usage_is_visible_only_to_admin(h: Harness):
    await h.repo.create_student("Гость Гостев", 2023, "2026-09-01", SUPER)
    marker = await h.repo.create_student("Отмечающий Один", 2023, "2026-09-01", SUPER)
    admin = await h.repo.create_student("Админ Админович", 2023, "2026-09-01", SUPER)
    await h.repo.bind_telegram(marker.id, MARKER)
    await h.repo.bind_telegram(admin.id, 41)
    await h.repo.set_role(marker.id, "marker")
    await h.repo.set_role(admin.id, "admin")

    await h.text(GUEST, "/start")
    assert "📈 Статистика бота" not in h.buttons()
    assert "📋 Логи контейнеров" not in h.buttons()
    await h.click(GUEST, "s:use")
    assert h.session.last("AnswerCallbackQuery").text == "Недостаточно прав для этого действия."

    await h.text(MARKER, "/start")
    assert "📈 Статистика бота" not in h.buttons()
    assert "📋 Логи контейнеров" not in h.buttons()
    await h.click(MARKER, "s:use")
    assert h.session.last("AnswerCallbackQuery").text == "Недостаточно прав для этого действия."

    await verify(h, "Гость", STUDENT)
    await h.text(41, "/start")
    assert "📈 Статистика бота" in h.buttons()
    assert "📋 Логи контейнеров" in h.buttons()
    await h.click(41, "s:use")
    text = h.last_text()
    # superadmin issued the link, guest opened the bot, marker and admin opened it, student verified
    assert "Пользовались ботом: <b>5</b>" in text
    assert "Верифицированы: <b>3</b>" in text
    assert "Не верифицированы: <b>2</b>" in text


async def test_author_button_names_the_maker(h: Harness):
    await h.text(GUEST, "/start")
    assert h.buttons()["✍️ Автор"] == "s:auth"
    await h.press(GUEST, "Автор")
    text = h.last_text()
    assert "Аарон Мамонов" in text
    assert "@AaronisheBeats" in text
    assert "https://t.me/AaronisheBeats" in text


async def test_guest_sees_public_menu_only(h: Harness):
    await h.text(GUEST, "/start")
    buttons = h.buttons()
    assert "📊 Посещаемость студентов" in buttons
    assert buttons["📑 Отчёт за текущий месяц"] == "s:rep"
    assert buttons["📑 Отчёт за прошлый месяц"] == "s:rpr"
    assert buttons["🗓 Месяцы и отчёты"] == "s:mon"
    assert "➕ Новое занятие" not in buttons
    assert "🩺 Больничные и отпросы" not in buttons
    assert "📢 Сообщение" not in buttons
    assert "🔗 Верификация" not in buttons
    assert "👥 Студенты" not in buttons
    assert "👤 Моя посещаемость" not in buttons
    # permission check is enforced in the handler, not just by hiding the button
    await h.click(GUEST, "s:new")
    assert h.session.last("AnswerCallbackQuery").text == "Недостаточно прав для этого действия."


async def test_guest_can_download_reports_but_not_close_months(h: Harness):
    await h.repo.create_student("Иванов Иван", 2023, "2026-09-01", SUPER)
    closed = await h.repo.create_event("Лекция", "mandatory", "2026-09-01", None, None, SUPER)
    await h.repo.update_event(closed.id, closes_month=1, month_title="Сентябрь 2026")
    await h.repo.create_event("Семинар", "mandatory", "2026-10-02", None, None, SUPER)

    await h.text(GUEST, "/start")
    await h.click(GUEST, "s:rep")
    current = h.session.last("SendDocument")
    assert current is not None and current.document.filename.startswith("Промежуточный_отчёт_")
    assert "Промежуточный отчёт:" in current.caption

    await h.click(GUEST, "s:rpr")
    previous = h.session.last("SendDocument")
    assert previous is not None and previous is not current
    assert "Отчёт: Сентябрь 2026" in previous.caption

    await h.click(GUEST, "s:mon")
    await h.press(GUEST, "Текущий")
    assert "Закрыть месяц" not in h.buttons()
    assert "Назначить конец месяца" not in h.buttons()
    await h.click(GUEST, "s:mon")
    await h.press(GUEST, "Сентябрь 2026")
    labels = h.buttons()
    assert "📑 Отчёт Excel" in labels and "📊 Сводка" in labels
    assert "Открыть обратно" not in labels and "Переименовать" not in labels
    await h.click(GUEST, f"monc:{closed.id}")
    assert h.session.last("AnswerCallbackQuery").text == "Недостаточно прав для этого действия."


async def test_full_flow(h: Harness):
    # superadmin menu
    await h.text(SUPER, "/start")
    assert "🛠 Сервис" in h.buttons()

    # bulk import with preview
    await h.click(SUPER, "s:stu")
    await h.press(SUPER, "Импорт списком")
    await h.text(SUPER, "иванов иван, 2023\nпетров пётр; 2024\nСидоров Сидор Сидорович 2022\nбез года\nиванов иван, 2023")
    text = h.last_text()
    assert "✅ Иванов Иван — 2023" in text
    assert "↩️ Иванов Иван — повтор в списке" in text
    assert "⚠️" in text and "без года" in text
    assert "Будет добавлено: <b>3</b>" in text
    # events are back-dated to September, so count students from 01.09
    await h.press(SUPER, "Другая дата учёта")
    await h.text(SUPER, "01.09.2026")
    assert "учитываются с <b>01.09.2026</b>" in h.last_text()
    await h.press(SUPER, "Добавить 3")
    students = await h.repo.list_students()
    assert [s.full_name for s in students] == ["Иванов Иван", "Петров Пётр", "Сидоров Сидор Сидорович"]
    assert {s.joined_on for s in students} == {"2026-09-01"}

    # add one more by hand
    await h.click(SUPER, "s:stu")
    await h.press(SUPER, "➕ Добавить")
    await h.text(SUPER, "козлов кирилл")
    await h.text(SUPER, "2023")
    await h.press(SUPER, "ПИН")
    await h.press(SUPER, "молитва")
    await h.text(SUPER, "рав Давид Шапиро")
    await h.press(SUPER, "Сегодня")
    assert "Козлов Кирилл" in h.last_text()
    kozlov = next(item for item in await h.repo.list_students() if item.full_name == "Козлов Кирилл")
    assert kozlov.direction == "ПИН"
    assert kozlov.track == "молитва"
    assert kozlov.judaica_group == "рав Давид Шапиро"

    # verification of three users
    await verify(h, "Иванов", CHIEF)
    await verify(h, "Петров", MARKER)
    await verify(h, "Сидоров", STUDENT)
    ivanov = await h.repo.get_student_by_telegram(CHIEF)
    assert ivanov is not None and ivanov.full_name == "Иванов Иван"

    # a used link cannot be reused
    link = (await h.repo._fetchall("SELECT token FROM verification_links WHERE used_at IS NOT NULL"))[0][0]
    await h.text(GUEST, f"/start v_{link}")
    assert "уже использована" in h.session.messages_to(GUEST)[-2]

    # superadmin makes Ivanov chief marker; chief marker makes Petrov marker
    await h.click(SUPER, "s:rol")
    await h.press(SUPER, "Назначить")
    await h.press(SUPER, "Иванов")
    await h.press(SUPER, "главный отмечающий")
    assert (await h.repo.get_student_by_telegram(CHIEF)).role == "chief_marker"
    assert any("главный отмечающий" in m for m in h.session.messages_to(CHIEF))

    await h.text(CHIEF, "/menu")
    assert "👥 Студенты" in h.buttons() and "🛠 Сервис" not in h.buttons()
    await h.click(CHIEF, "s:rol")
    await h.press(CHIEF, "Назначить")
    await h.press(CHIEF, "Петров")
    labels = list(h.buttons())
    assert any("→ отмечающий" in l for l in labels) and not any("→ админ" in l for l in labels)
    assert any("→ назначающий отмечающий" in l for l in labels)
    await h.press(CHIEF, "→ отмечающий")
    assert (await h.repo.get_student_by_telegram(MARKER)).role == "marker"

    # marker cannot change the chief's role
    await h.text(MARKER, "/menu")
    assert "🎖 Роли" not in h.buttons()
    assert "🩺 Больничные и отпросы" in h.buttons()
    assert "👥 Студенты" in h.buttons()
    assert "🔗 Верификация" not in h.buttons()
    await h.click(MARKER, "rola:1:marker")
    assert "Недостаточно прав" in h.session.last("AnswerCallbackQuery").text

    # marker creates a template and an event from it, dated in the past
    await h.click(MARKER, "s:tpl")
    await h.press(MARKER, "Новый шаблон")
    await h.text(MARKER, "Лекция по истории")
    await h.press(MARKER, "Обязательное")
    await h.text(MARKER, "9:00")
    assert any("Лекция по истории" in b and "09:00" in b for b in h.buttons())

    await h.click(MARKER, "s:new")
    await h.press(MARKER, "Лекция по истории")
    await h.text(MARKER, "01.09.2026")
    await h.press(MARKER, "⏰ 09:00")
    assert "Отметка присутствия" in h.last_text()
    events = await h.repo.list_events()
    assert len(events) == 1 and events[0].event_date == "2026-09-01" and events[0].start_time == "09:00"
    event1 = events[0]

    # toggle attendance on and off through the buttons
    await h.press(MARKER, "Иванов")
    assert await h.repo.is_present(event1.id, ivanov.id)
    assert "✅ Иванов Иван" in h.buttons()
    assert "Отмечено: <b>1</b>" in h.last_text()
    await h.press(MARKER, "✅ Иванов Иван")
    assert not await h.repo.is_present(event1.id, ivanov.id)
    await h.press(MARKER, "Иванов")
    await h.press(MARKER, "Петров")
    await h.press(MARKER, "Сидоров")
    assert "Отмечено: <b>3</b>" in h.last_text()

    # manual event (no template), free kind, "now"
    await h.click(MARKER, "s:new")
    await h.press(MARKER, "Без шаблона")
    await h.text(MARKER, "05.09.2026")
    await h.press(MARKER, "Без времени")
    await h.text(MARKER, "Субботник")
    await h.press(MARKER, "Свободное")
    event2 = (await h.repo.list_events())[-1]
    assert event2.kind == "free" and event2.title == "Субботник"
    await h.press(MARKER, "Иванов")

    # third mandatory event, nobody but Ivanov
    await h.click(MARKER, "s:new")
    await h.press(MARKER, "Лекция по истории")
    await h.text(MARKER, "10.09.2026")
    await h.press(MARKER, "Без времени")
    event3 = (await h.repo.list_events())[-1]
    await h.press(MARKER, "Иванов")

    # sick leave for Petrov covering event3
    await h.click(MARKER, "s:exc")
    await h.press(MARKER, "➕ Добавить")
    await h.press(MARKER, "Петров")
    await h.press(MARKER, "Больничный")
    await h.text(MARKER, "09.09.2026")
    await h.text(MARKER, "12.09.2026")
    await h.text(MARKER, "справка 12")
    assert "Больничный" in h.last_text() and "09.09.2026 — 12.09.2026" in h.last_text()

    # public stats: guest looks at Petrov -> 2 mandatory, 1 present, 1 excused = 100%
    await h.text(GUEST, "/start")
    await h.click(GUEST, "s:att")
    await h.press(GUEST, "Петров")
    await h.press(GUEST, "Текущий")
    text = h.last_text()
    assert "<b>100,00%</b>" in text and "🩺" in text
    # Ivanov: 2/2 + 1 free = 150%
    await h.click(GUEST, "s:att")
    await h.press(GUEST, "Иванов")
    await h.press(GUEST, "Текущий")
    assert "<b>150,00%</b>" in h.last_text()

    # student request about event3, marker approves it
    await h.text(STUDENT, "/menu")
    assert "👤 Моя посещаемость" in h.buttons()
    await h.click(STUDENT, "s:nreq")
    await h.press(STUDENT, "Текущий")
    await h.press(STUDENT, "10.09")
    await h.press(STUDENT, "Далее")
    await h.text(STUDENT, "Я был, сидел сзади")
    assert any("Новый запрос" in m for m in h.session.messages_to(MARKER))
    await h.text(MARKER, "/menu")
    assert "📨 Запросы (1)" in h.buttons()
    await h.click(MARKER, "s:req")
    await h.press(MARKER, "Сидоров")
    await h.press(MARKER, "✅ Отметить")
    assert await h.repo.is_present(event3.id, (await h.repo.get_student_by_telegram(STUDENT)).id)
    assert any("запрос одобрен" in m for m in h.session.messages_to(STUDENT))
    assert await h.repo.count_open_requests() == 0

    # current-month Excel from the main menu (open period, so interim)
    await h.text(MARKER, "/menu")
    assert h.buttons()["📑 Отчёт за текущий месяц"] == "s:rep"
    assert h.buttons()["📑 Отчёт за прошлый месяц"] == "s:rpr"
    await h.click(MARKER, "s:rep")
    current = h.session.last("SendDocument")
    assert current is not None and current.document.filename.startswith("Промежуточный_отчёт_")
    assert current.document.filename.endswith(".xlsx")
    assert "Промежуточный отчёт:" in current.caption
    await h.click(MARKER, "s:rpr")
    assert h.session.last("AnswerCallbackQuery").text == "Прошлого месяца ещё нет."
    assert h.session.last("SendDocument") is current

    # close the month at event3, then report
    await h.click(MARKER, "s:mon")
    await h.press(MARKER, "Текущий")
    await h.press(MARKER, "Закрыть месяц")
    await h.press(MARKER, "10.09")
    assert "Сентябрь 2026" in h.last_text() and "закрыт" in h.last_text()
    await h.press(MARKER, "Отчёт Excel")
    doc = h.session.last("SendDocument")
    assert doc is not None and doc.document.filename.endswith(".xlsx")
    assert "Отчёт: Сентябрь 2026" in doc.caption
    await h.text(MARKER, "/menu")
    await h.click(MARKER, "s:rpr")
    previous = h.session.last("SendDocument")
    assert previous is not None and previous is not doc
    assert previous.document.filename.endswith(".xlsx")
    assert "Отчёт: Сентябрь 2026" in previous.caption

    # the next event opens a new period automatically
    await h.click(MARKER, "s:new")
    await h.press(MARKER, "Лекция по истории")
    await h.text(MARKER, "02.10.2026")
    await h.press(MARKER, "Без времени")
    assert "закрытого месяца" in h.last_text()
    await h.press(MARKER, "Оставить в текущем")
    await h.click(MARKER, "s:mon")
    labels = list(h.buttons())
    assert any("Сентябрь 2026 · 3 зан." in l for l in labels)
    assert any("Текущий: Октябрь 2026 · 1 зан." in l for l in labels)

    # move the month end to event2, rename, reopen
    await h.press(MARKER, "Сентябрь 2026")
    await h.press(MARKER, "Другое последнее занятие")
    await h.press(MARKER, "05.09")
    assert (await h.repo.get_event(event2.id)).closes_month == 1
    assert (await h.repo.get_event(event3.id)).closes_month == 0
    await h.press(MARKER, "Переименовать")
    await h.text(MARKER, "Сентябрь (укороченный)")
    assert "Сентябрь (укороченный)" in h.last_text()
    await h.press(MARKER, "Открыть обратно")
    await h.press(MARKER, "❌ Открыть обратно")
    assert all(e.closes_month == 0 for e in await h.repo.list_events())

    # audit log is visible only to the superadmin and records roles
    await h.click(MARKER, "s:aud")
    assert "Недостаточно прав" in h.session.last("AnswerCallbackQuery").text
    await h.click(STUDENT, "s:aud")
    assert "Недостаточно прав" in h.session.last("AnswerCallbackQuery").text
    await h.click(SUPER, "s:aud")
    text = h.last_text()
    assert "Журнал действий" in text and "(отмечающий) открыл месяц обратно" in text
    await h.press(SUPER, "»")
    await h.press(SUPER, "»")
    await h.press(SUPER, "»")
    assert "(суперадмин) добавил студента" in h.last_text()
    # per-event history stays available to markers
    await h.click(MARKER, f"evh:{event1.id}:0")
    assert "отметил присутствие" in h.last_text() and "снял отметку" in h.last_text()

    # chief transfers his role to Petrov, keeps "marker"
    await h.text(CHIEF, "/menu")
    await h.click(CHIEF, "s:rol")
    await h.press(CHIEF, "Передать роль")
    await h.press(CHIEF, "Петров")
    await h.press(CHIEF, "🔁 Передать")
    assert (await h.repo.get_student_by_telegram(MARKER)).role == "chief_marker"
    assert (await h.repo.get_student_by_telegram(CHIEF)).role == "marker"

    # removing a student hides them from marking; history stays
    await h.text(MARKER, "/menu")
    await h.click(MARKER, "s:stu")
    await h.press(MARKER, "📋 Список")
    await h.press(MARKER, "Козлов")
    await h.press(MARKER, "Удалить из группы")
    await h.press(MARKER, "🗑 Удалить")
    assert len(await h.repo.list_students()) == 3
    await h.click(MARKER, f"mark:{event1.id}")
    assert "Козлов" not in " ".join(h.buttons())

    # superadmin service panel + manual backup
    await h.click(SUPER, "s:srv")
    assert "Версия БД" in h.last_text()
    await h.press(SUPER, "Прислать бэкап")
    name = h.session.last("SendDocument").document.filename
    assert name.startswith("stars-counter-backup_") and name.endswith(".zip")


async def test_lower_role_cannot_remove_or_unlink_higher(h: Harness):
    chief = await h.repo.create_student("Главный Отмечающий", 2023, "2026-09-01", SUPER)
    admin = await h.repo.create_student("Админ Админович", 2023, "2026-09-01", SUPER)
    await h.repo.bind_telegram(chief.id, CHIEF)
    await h.repo.bind_telegram(admin.id, 50)
    await h.repo.set_role(chief.id, "chief_marker")
    await h.repo.set_role(admin.id, "admin")
    await h.text(CHIEF, "/start")
    await h.click(CHIEF, f"std:{admin.id}")
    assert "Удалить" in h.last_text()
    await h.press(CHIEF, "🗑 Удалить")
    assert "Нельзя" in h.session.last("AnswerCallbackQuery").text
    assert (await h.repo.get_student(admin.id)).is_active
    assert (await h.repo.get_student(admin.id)).role == "admin"
    await h.click(CHIEF, f"stunlc:{admin.id}")
    assert "Нельзя" in h.session.last("AnswerCallbackQuery").text
    assert (await h.repo.get_student(admin.id)).telegram_id == 50


async def test_rename_refuses_an_existing_name(h: Harness):
    await h.repo.create_student("Иванов Иван", 2023, "2026-09-01", SUPER)
    other = await h.repo.create_student("Петров Пётр", 2023, "2026-09-01", SUPER)
    removed = await h.repo.create_student("Сидоров Сидор", 2023, "2026-09-01", SUPER)
    await h.repo.remove_student(removed.id, "2026-10-01")
    await h.text(SUPER, "/start")
    await h.click(SUPER, f"ste:name:{other.id}")
    await h.text(SUPER, "иванов иван")
    assert "уже есть" in h.last_text()
    assert (await h.repo.get_student(other.id)).full_name == "Петров Пётр"
    await h.text(SUPER, "сидоров сидор")
    assert "удалённых" in h.last_text()
    assert (await h.repo.get_student(other.id)).full_name == "Петров Пётр"


async def test_marking_skips_student_not_yet_enrolled(h: Harness):
    late = await h.repo.create_student("Поздний Пётр", 2024, "2026-10-01", SUPER)
    event = await h.repo.create_event("Лекция", "mandatory", "2026-09-01", "10:00", None, SUPER)
    await h.text(SUPER, "/start")
    await h.click(SUPER, f"mark:{event.id}")
    assert "Не учитываются на эту дату: 1" in h.last_text()
    await h.press(SUPER, "Поздний")
    assert not await h.repo.is_present(event.id, late.id)
    assert "не учитывается" in h.session.last("AnswerCallbackQuery").text


async def test_card_closer_moves_existing_boundary(h: Harness):
    first = await h.repo.create_event("Первое", "mandatory", "2026-09-01", None, None, SUPER)
    second = await h.repo.create_event("Второе", "mandatory", "2026-09-10", None, None, SUPER)
    await h.repo.update_event(second.id, closes_month=1, month_title="Сентябрь 2026")
    await h.text(SUPER, "/start")
    await h.click(SUPER, f"ev:{first.id}")
    await h.press(SUPER, "🔚 Последнее в месяце")
    assert (await h.repo.get_event(first.id)).closes_month == 1
    assert (await h.repo.get_event(first.id)).month_title == "Сентябрь 2026"
    assert (await h.repo.get_event(second.id)).closes_month == 0


async def test_backdated_lesson_asks_which_month_it_belongs_to(h: Harness):
    from datetime import date

    from services.periods import build_periods, scheduled_month_end, set_scheduled_month_end
    from utils.time import local_today

    today = local_today(h.config.timezone)
    closed = await h.repo.create_event("Лекция", "mandatory", "2026-09-10", "09:00", None, SUPER)
    await h.repo.update_event(closed.id, closes_month=1, month_title="Сентябрь 2026")
    await h.repo.create_event("Между", "mandatory", "2026-10-02", None, None, SUPER)
    await set_scheduled_month_end(h.repo, date(2026, 10, 12))
    await h.text(SUPER, "/start")

    await h.click(SUPER, "s:new")
    await h.press(SUPER, "Без шаблона")
    await h.text(SUPER, "01.09.2026")
    await h.press(SUPER, "Без времени")
    await h.text(SUPER, "Раннее")
    await h.press(SUPER, "Обязательное")
    assert "Отметка присутствия" in h.last_text()

    await h.click(SUPER, "s:new")
    await h.press(SUPER, "Без шаблона")
    await h.text(SUPER, today.strftime("%d.%m.%Y"))
    await h.press(SUPER, "Без времени")
    await h.text(SUPER, "Сегодняшнее")
    await h.press(SUPER, "Обязательное")
    assert "Отметка присутствия" in h.last_text()

    await h.click(SUPER, "s:new")
    await h.press(SUPER, "Без шаблона")
    await h.text(SUPER, "08.10.2026")
    await h.press(SUPER, "Без времени")
    await h.text(SUPER, "Забытое")
    await h.press(SUPER, "Свободное")
    text = h.last_text()
    assert "08.10.2026" in text and "Сентябрь 2026" in text and "Между 02.10.2026" in text
    await h.press(SUPER, "Назад")
    assert "Время начала" in h.last_text()
    await h.press(SUPER, "Без времени")
    await h.text(SUPER, "Забытое")
    await h.press(SUPER, "Свободное")
    await h.press(SUPER, "Добавить в закрытый месяц")
    assert "последнее в месяце «Сентябрь 2026»" in h.session.last("AnswerCallbackQuery").text
    forgotten = next(item for item in await h.repo.list_events() if item.title == "Забытое")
    assert forgotten.closes_month == 1 and forgotten.month_title == "Сентябрь 2026" and forgotten.kind == "free"
    assert (await h.repo.get_event(closed.id)).closes_month == 0
    periods = build_periods(await h.repo.list_events(), today)
    assert [item.title for item in periods[0].events] == ["Раннее", "Лекция", "Между", "Забытое"]
    assert [item.title for item in periods[1].events] == ["Сегодняшнее"]
    assert await scheduled_month_end(h.repo) is None

    await h.click(SUPER, "s:new")
    await h.press(SUPER, "Без шаблона")
    await h.text(SUPER, "12.10.2026")
    await h.press(SUPER, "Без времени")
    await h.text(SUPER, "Новое")
    await h.press(SUPER, "Обязательное")
    assert "12.10.2026" in h.last_text()
    await set_scheduled_month_end(h.repo, date(2026, 10, 12))
    await h.press(SUPER, "Оставить в текущем")
    kept = next(item for item in await h.repo.list_events() if item.title == "Новое")
    assert kept.closes_month == 0
    assert await scheduled_month_end(h.repo) is None
    await h.click(SUPER, "s:mon")
    assert (await h.repo.get_event(kept.id)).closes_month == 0
    actions = [entry.action for entry in await h.repo.list_audit(limit=20)]
    assert "month.move" in actions and "month.unschedule" in actions


async def test_open_sick_leave_covers_until_it_is_closed(h: Harness):
    from services.stats import STATUS_ABSENT, STATUS_EXCUSED, compute_student_stats

    student = await h.repo.create_student("Больной Борис", 2023, "2026-09-01", SUPER)
    await h.repo.create_event("До", "mandatory", "2026-09-01", None, None, SUPER)
    await h.repo.create_event("Во время", "mandatory", "2026-09-10", None, None, SUPER)
    await h.repo.create_event("После", "mandatory", "2026-09-20", None, None, SUPER)

    await h.text(SUPER, "/start")
    await h.click(SUPER, "s:exc")
    await h.press(SUPER, "➕ Добавить")
    await h.press(SUPER, "Больной")
    await h.press(SUPER, "Отпрос")
    await h.text(SUPER, "05.09.2026")
    assert "Открытый" in h.buttons()

    await h.click(SUPER, "s:exc")
    await h.press(SUPER, "➕ Добавить")
    await h.press(SUPER, "Больной")
    await h.press(SUPER, "Больничный")
    await h.text(SUPER, "05.09.2026")
    assert "Открытый" in h.buttons()
    await h.press(SUPER, "Открытый")
    await h.press(SUPER, "Без комментария")
    assert "с 05.09.2026, открыт" in h.last_text()

    events = await h.repo.list_events()
    excuses = await h.repo.list_excuses(student_id=student.id)
    stats = compute_student_stats(student, events, set(), excuses)
    assert [row.status for row in stats.rows] == [STATUS_ABSENT, STATUS_EXCUSED, STATUS_EXCUSED]

    await h.press(SUPER, "Закрыть")
    await h.text(SUPER, "01.09.2026")
    assert "раньше даты начала" in h.last_text()
    await h.text(SUPER, "12.09.2026")
    assert "05.09.2026 — 12.09.2026" in h.last_text()
    assert "открыт" not in h.last_text().lower()

    closed = await h.repo.list_excuses(student_id=student.id)
    stats = compute_student_stats(student, events, set(), closed)
    assert [row.status for row in stats.rows] == [STATUS_ABSENT, STATUS_EXCUSED, STATUS_ABSENT]
    actions = [entry.action for entry in await h.repo.list_audit(limit=10)]
    assert "excuse.add" in actions and "excuse.close" in actions


async def test_excuse_lists_filter_by_status_and_kind(h: Harness):
    sick = await h.repo.create_student("Больной Борис", 2023, "2026-09-01", SUPER)
    away = await h.repo.create_student("Отпросный Олег", 2023, "2026-09-01", SUPER)
    await h.repo.create_excuse(sick.id, "sick", "2026-09-01", None, None, SUPER)
    await h.repo.create_excuse(sick.id, "sick", "2026-08-01", "2026-08-05", None, SUPER)
    await h.repo.create_excuse(away.id, "leave", "2026-09-03", None, None, SUPER)
    await h.repo.create_excuse(away.id, "leave", "2026-09-02", "2026-09-02", None, SUPER)
    await h.text(SUPER, "/start")
    await h.click(SUPER, "s:exc")
    assert any(text.startswith("[Открытые") for text in h.buttons())
    assert any(text.startswith("[Все") for text in h.buttons())
    open_rows = [text for text in h.buttons() if "·" in text]
    assert len(open_rows) == 2
    assert any(text.startswith("🤒") and "открыт" in text for text in open_rows)
    assert any(text.startswith("📝") and "открыт" in text for text in open_rows)

    await h.press(SUPER, "Больничные")
    sick_only = [text for text in h.buttons() if "·" in text]
    assert len(sick_only) == 1 and sick_only[0].startswith("🤒")

    await h.press(SUPER, "Отпросы")
    leave_only = [text for text in h.buttons() if "·" in text]
    assert len(leave_only) == 1 and "открыт" in leave_only[0]

    await h.press(SUPER, "Закрытые")
    closed_leave = [text for text in h.buttons() if "·" in text]
    assert len(closed_leave) == 1 and "02.09.2026" in closed_leave[0]
    assert "открыт" not in closed_leave[0]

    await h.press(SUPER, "Все")
    closed_rows = [text for text in h.buttons() if "·" in text]
    assert len(closed_rows) == 2
    assert any("01.08.2026" in text for text in closed_rows)
    assert any("02.09.2026" in text for text in closed_rows)

    await h.press(SUPER, "Больной")
    assert "01.08.2026 — 05.08.2026" in h.last_text()
    await h.press(SUPER, "Назад")
    assert any(text.startswith("[Закрытые") for text in h.buttons())
    assert any(text.startswith("[Все") for text in h.buttons())
    assert any("01.08.2026" in text for text in h.buttons())


async def test_excuse_list_is_paged(h: Harness):
    student = await h.repo.create_student("Больной Борис", 2023, "2026-09-01", SUPER)
    for day in range(1, 10):
        await h.repo.create_excuse(student.id, "sick", f"2026-09-{day:02d}", f"2026-09-{day:02d}", None, SUPER)
    await h.text(SUPER, "/start")
    await h.click(SUPER, "s:exc")
    await h.press(SUPER, "Закрытые")
    assert "1/2" in h.buttons()
    first_page = [text for text in h.buttons() if "·" in text]
    await h.press(SUPER, "»")
    assert "2/2" in h.buttons()
    second_page = [text for text in h.buttons() if "·" in text]
    assert first_page and second_page and set(first_page).isdisjoint(second_page)


async def test_deleting_month_closer_keeps_the_month(h: Harness):
    first = await h.repo.create_event("Первое", "mandatory", "2026-09-01", None, None, SUPER)
    second = await h.repo.create_event("Второе", "mandatory", "2026-09-10", None, None, SUPER)
    await h.repo.update_event(second.id, closes_month=1, month_title="Сентябрь 2026")
    later = await h.repo.create_event("Октябрь", "mandatory", "2026-10-02", None, None, SUPER)
    await h.text(SUPER, "/start")
    await h.click(SUPER, f"evd:{second.id}")
    await h.press(SUPER, "🗑 Удалить")
    assert (await h.repo.get_event(second.id)).deleted_at
    kept = await h.repo.get_event(first.id)
    assert kept.closes_month == 1 and kept.month_title == "Сентябрь 2026"
    assert (await h.repo.get_event(later.id)).closes_month == 0


async def test_time_edit_tells_when_event_changes_month(h: Harness):
    closer = await h.repo.create_event("Утро", "mandatory", "2026-09-10", "09:00", None, SUPER)
    later = await h.repo.create_event("День", "mandatory", "2026-09-10", "12:00", None, SUPER)
    await h.repo.update_event(closer.id, closes_month=1, month_title="Сентябрь 2026")
    await h.text(SUPER, "/start")
    await h.click(SUPER, f"ev:{later.id}")
    await h.press(SUPER, "🕐 Время")
    await h.text(SUPER, "08:00")
    assert "теперь в месяце «Сентябрь 2026»" in h.last_text()
    assert (await h.repo.get_event(later.id)).start_time == "08:00"


async def test_month_end_can_be_chosen_ahead_of_the_lesson(h: Harness):
    november = await h.repo.create_event("Ноябрь", "mandatory", "2026-11-03", None, None, SUPER)
    await h.text(SUPER, "/start")
    await h.click(SUPER, "s:mon")
    await h.press(SUPER, "Текущий")
    await h.press(SUPER, "Назначить конец месяца")
    await h.text(SUPER, "не дата")
    assert "Не понял дату" in h.last_text()
    await h.text(SUPER, "20.12.2026")
    assert "20.12.2026" in h.last_text()
    assert "Конец месяца" in h.last_text()
    assert await h.repo.db.get_system("open_month_ends_on") == "2026-12-20"
    assert (await h.repo.get_event(november.id)).closes_month == 0

    morning = await h.repo.create_event("Утро", "mandatory", "2026-12-20", "09:00", None, SUPER)
    await h.click(SUPER, "s:mon")
    assert (await h.repo.get_event(morning.id)).closes_month == 1
    assert (await h.repo.get_event(november.id)).closes_month == 0
    assert any("Декабрь 2026" in label for label in h.buttons())

    afternoon = await h.repo.create_event("День", "mandatory", "2026-12-20", "12:00", None, SUPER)
    await h.click(SUPER, "s:mon")
    assert (await h.repo.get_event(afternoon.id)).closes_month == 1
    assert (await h.repo.get_event(morning.id)).closes_month == 0

    await h.press(SUPER, "Текущий")
    await h.press(SUPER, "Назначить конец месяца")
    await h.click(SUPER, "med:2026-11-01")
    assert "уже в закрытом месяце" in h.session.last("AnswerCallbackQuery").text
    assert await h.repo.db.get_system("open_month_ends_on") == "2026-12-20"

    await h.click(SUPER, "medx")
    assert await h.repo.db.get_system("open_month_ends_on") in (None, "")
    assert "убрана" in (h.session.last("AnswerCallbackQuery").text or "")


async def test_month_end_cannot_jump_over_a_period(h: Harness):
    first = await h.repo.create_event("Сентябрь", "mandatory", "2026-09-01", None, None, SUPER)
    october = await h.repo.create_event("Октябрь", "mandatory", "2026-10-01", None, None, SUPER)
    november = await h.repo.create_event("Ноябрь", "mandatory", "2026-11-01", None, None, SUPER)
    await h.repo.update_event(first.id, closes_month=1, month_title="Сентябрь 2026")
    await h.repo.update_event(october.id, closes_month=1, month_title="Октябрь 2026")
    await h.repo.update_event(november.id, closes_month=1, month_title="Ноябрь 2026")
    await h.text(SUPER, "/start")
    await h.click(SUPER, f"monce:{first.id}:{november.id}")
    assert "другого месяца" in h.session.last("AnswerCallbackQuery").text
    assert (await h.repo.get_event(first.id)).closes_month == 1
    assert (await h.repo.get_event(october.id)).month_title == "Октябрь 2026"
    assert (await h.repo.get_event(november.id)).month_title == "Ноябрь 2026"


async def test_my_attendance_opens_the_current_month(h: Harness):
    student = await h.repo.create_student("Сидоров Сидор", 2023, "2026-09-01", SUPER)
    await h.repo.bind_telegram(student.id, STUDENT)
    september = await h.repo.create_event("Лекция", "mandatory", "2026-09-01", "10:00", None, SUPER)
    october = await h.repo.create_event("Семинар", "mandatory", "2026-10-02", "10:00", None, SUPER)
    await h.repo.update_event(september.id, closes_month=1, month_title="Сентябрь 2026")
    await h.repo.set_presence(october.id, student.id, True, SUPER)

    await h.text(STUDENT, "/start")
    assert "📅 Прошлый месяц" not in h.buttons()
    await h.click(STUDENT, "s:my")
    assert "Текущий: Октябрь 2026" in h.last_text()
    assert "Семинар" in h.last_text()
    assert "<b>100,00%</b>" in h.last_text()
    assert "Лекция" not in h.last_text()
    assert list(h.buttons()) == ["📆 Все месяцы", "📅 Прошлый", "🏠 Меню"]

    await h.press(STUDENT, "Прошлый")
    assert "Сентябрь 2026" in h.last_text()
    assert "Лекция" in h.last_text()
    assert "Семинар" not in h.last_text()
    assert list(h.buttons()) == ["📆 Все месяцы", "📅 Текущий", "🏠 Меню"]
    await h.press(STUDENT, "Текущий")
    assert "Семинар" in h.last_text()

    await h.press(STUDENT, "Все месяцы")
    assert "Выберите месяц" in h.last_text()
    await h.press(STUDENT, "Сентябрь 2026")
    assert "Лекция" in h.last_text()
    assert list(h.buttons()) == ["📆 Все месяцы", "📅 Текущий", "🏠 Меню"]


async def test_previous_month_button_without_a_closed_month(h: Harness):
    student = await h.repo.create_student("Сидоров Сидор", 2023, "2026-09-01", SUPER)
    await h.repo.bind_telegram(student.id, STUDENT)
    await h.repo.create_event("Семинар", "mandatory", "2026-10-02", "10:00", None, SUPER)
    await h.text(STUDENT, "/start")
    assert "📅 Прошлый месяц" not in h.buttons()
    await h.click(STUDENT, "s:my")
    await h.press(STUDENT, "Прошлый")
    assert h.session.last("AnswerCallbackQuery").text == "Прошлого месяца ещё нет."


async def test_student_card_toggles_attendance_by_event(h: Harness):
    student = await h.repo.create_student("Иванов Иван", 2023, "2026-09-01", SUPER)
    marker = await h.repo.create_student("Отмечающий Марк", 2023, "2026-09-01", SUPER)
    await h.repo.bind_telegram(marker.id, MARKER)
    await h.repo.set_role(marker.id, "assigning_marker")
    september = await h.repo.create_event("Лекция", "mandatory", "2026-09-01", "10:00", None, SUPER)
    october = await h.repo.create_event("Семинар", "mandatory", "2026-10-02", "10:00", None, SUPER)
    await h.repo.update_event(september.id, closes_month=1, month_title="Сентябрь 2026")

    await h.text(MARKER, "/start")
    await h.click(MARKER, "s:stu")
    await h.press(MARKER, "Список")
    await h.press(MARKER, "Иванов")
    await h.press(MARKER, "Занятия")
    assert "Текущий: Октябрь 2026" in h.last_text()
    assert "Процент посещаемости: <b>0,00%</b>" in h.last_text()
    assert any("Семинар" in label for label in h.buttons())
    assert not any("Лекция" in label for label in h.buttons())

    await h.press(MARKER, "Семинар")
    assert await h.repo.is_present(october.id, student.id)
    assert "Отмечено" in (h.session.last("AnswerCallbackQuery").text or "")
    assert "Процент посещаемости: <b>100,00%</b>" in h.last_text()
    await h.press(MARKER, "Семинар")
    assert not await h.repo.is_present(october.id, student.id)
    assert "Процент посещаемости: <b>0,00%</b>" in h.last_text()

    await h.press(MARKER, "Все месяцы")
    await h.press(MARKER, "Сентябрь 2026")
    await h.press(MARKER, "Лекция")
    assert await h.repo.is_present(september.id, student.id)
    assert "Семинар" not in h.last_text()


async def test_student_events_show_sick_leave_and_leave_as_already_counted(h: Harness):
    student = await h.repo.create_student("Рыжов Максим", 2023, "2026-09-01", SUPER)
    marker = await h.repo.create_student("Отмечающий Марк", 2023, "2026-09-01", SUPER)
    await h.repo.bind_telegram(marker.id, MARKER)
    await h.repo.set_role(marker.id, "assigning_marker")
    await h.repo.create_event("Хеврута", "mandatory", "2026-11-06", "19:00", None, SUPER)
    await h.repo.create_event("Танах", "mandatory", "2026-11-09", "19:00", None, SUPER)
    await h.repo.create_event("Молитва", "free", "2026-11-06", "20:00", None, SUPER)
    await h.repo.create_event("Кружок", "free", "2026-11-09", "20:00", None, SUPER)
    attended = await h.repo.create_event("Галаха", "mandatory", "2026-11-06", "18:00", None, SUPER)
    await h.repo.create_event("Талмуд", "mandatory", "2026-11-11", "19:00", None, SUPER)
    await h.repo.set_presence(attended.id, student.id, True, MARKER)
    await h.repo.create_excuse(student.id, "sick", "2026-11-06", "2026-11-06", None, SUPER)
    await h.repo.create_excuse(student.id, "leave", "2026-11-09", "2026-11-09", None, SUPER)

    await h.text(MARKER, "/start")
    await h.click(MARKER, "s:stu")
    await h.press(MARKER, "Список")
    await h.press(MARKER, "Рыжов")
    await h.press(MARKER, "Занятия")

    labels = list(h.buttons())
    assert any(label.startswith("🤒") and "Хеврута" in label and label.endswith("больничный") for label in labels)
    assert any(label.startswith("📝") and "Танах" in label and label.endswith("отпрос") for label in labels)
    assert any(label.startswith("🤒") and "Молитва" in label and "больничный" in label for label in labels)
    assert any(label.startswith("❌") and "Кружок" in label and "отпрос" not in label for label in labels)
    assert any(label.startswith("❌") and "Талмуд" in label for label in labels)
    assert any(label.startswith("✅") and "Галаха" in label and "больничный" not in label for label in labels)
    assert "Отмечено: <b>1</b> из 6" in h.last_text()
    assert "По больничному или отпросу уже засчитано: <b>3</b>" in h.last_text()
    assert "уже засчитано по больничному" in h.last_text()
    assert "Процент посещаемости: <b>100,00%</b>" in h.last_text()

    await h.press(MARKER, "Талмуд")
    assert "Процент посещаемости: <b>125,00%</b>" in h.last_text()
    await h.press(MARKER, "Талмуд")
    assert "Процент посещаемости: <b>100,00%</b>" in h.last_text()

    await h.press(MARKER, "Хеврута")
    assert any(label.startswith("✅") and "Хеврута" in label and "больничный" not in label for label in h.buttons())
    assert "По больничному или отпросу уже засчитано: <b>2</b>" in h.last_text()
    assert "Процент посещаемости: <b>100,00%</b>" in h.last_text()
    await h.press(MARKER, "Хеврута")
    assert any(label.startswith("🤒") and "Хеврута" in label and label.endswith("больничный") for label in h.buttons())


async def test_student_requests_several_events_and_sees_open_and_closed(h: Harness):
    student = await h.repo.create_student("Сидоров Сидор", 2023, "2026-09-01", SUPER)
    other = await h.repo.create_student("Чужой Чужак", 2023, "2026-09-01", SUPER)
    marker = await h.repo.create_student("Отмечающий Марк", 2023, "2026-09-01", SUPER)
    await h.repo.bind_telegram(student.id, STUDENT)
    await h.repo.bind_telegram(marker.id, MARKER)
    await h.repo.set_role(marker.id, "marker")
    lecture = await h.repo.create_event("Лекция", "mandatory", "2026-09-02", "10:00", None, MARKER)
    seminar = await h.repo.create_event("Семинар", "mandatory", "2026-09-05", None, None, MARKER)
    lesson = await h.repo.create_event("Урок", "mandatory", "2026-09-08", None, None, MARKER)

    await h.text(STUDENT, "/menu")
    assert h.buttons()["📂 Мои запросы"] == "s:mrq"
    await h.click(STUDENT, "s:nreq")
    await h.press(STUDENT, "Текущий")
    await h.press(STUDENT, "Далее")
    assert h.session.last("AnswerCallbackQuery").text == "Выберите хотя бы одно занятие."
    await h.press(STUDENT, "Выбрать все")
    assert "Далее · 3" in h.buttons()
    assert "Снять все" in h.buttons()
    await h.press(STUDENT, "08.09")
    assert "Далее · 2" in h.buttons()
    await h.press(STUDENT, "Далее")
    assert "⬅️ Назад" in h.buttons()
    assert "Лекция" in h.last_text() and "Семинар" in h.last_text() and "Урок" not in h.last_text()
    await h.text(STUDENT, "был на обоих")
    assert "Отправлено 2 запроса" in h.last_text() or any("Отправлено 2 запроса" in m for m in h.session.messages_to(STUDENT))
    assert await h.repo.count_open_requests() == 2
    notes = [m for m in h.session.messages_to(MARKER) if "Новый запрос" in m]
    assert len(notes) == 1 and "Лекция" in notes[0] and "Семинар" in notes[0] and "Урок" not in notes[0]

    await h.click(STUDENT, "s:nreq")
    await h.press(STUDENT, "Текущий")
    labels = list(h.buttons())
    assert any(label.startswith("⏳") and "Лекция" in label for label in labels)
    assert any(label.startswith("⏳") and "Семинар" in label for label in labels)
    assert any("Урок" in label and not label.startswith(("⏳", "✅")) for label in labels)
    await h.press(STUDENT, "Лекция")
    assert "необработанный запрос" in (h.session.last("AnswerCallbackQuery").text or "")
    await h.press(STUDENT, "Выбрать все")
    assert "Далее · 1" in h.buttons()
    await h.press(STUDENT, "Мои запросы")
    assert "⬅️ Назад" in h.buttons()
    assert "Лекция" in "".join(h.buttons()) and "Семинар" in "".join(h.buttons())
    assert not any("Урок" in label for label in h.buttons())
    await h.press(STUDENT, "Лекция")
    assert "ожидает" in h.last_text() and "был на обоих" in h.last_text()
    await h.press(STUDENT, "Назад")
    await h.press(STUDENT, "Закрытые")
    assert "Закрытых запросов нет." in h.last_text()

    await h.text(MARKER, "/menu")
    assert "📨 Запросы (2)" in h.buttons()
    await h.click(MARKER, "s:mrq")
    assert "Открытых запросов нет." in h.last_text()
    assert not any("Лекция" in label for label in h.buttons())
    await h.click(MARKER, "s:req")
    await h.press(MARKER, "Лекция")
    await h.press(MARKER, "✅ Отметить")
    assert await h.repo.is_present(lecture.id, student.id)

    await h.text(MARKER, "/menu")
    await h.click(MARKER, "s:req")
    await h.press(MARKER, "Семинар")
    await h.press(MARKER, "❌ Отклонить")
    await h.text(MARKER, "не было в списке")
    assert not await h.repo.is_present(seminar.id, student.id)
    assert not await h.repo.is_present(lesson.id, student.id)

    await h.text(STUDENT, "/menu")
    await h.click(STUDENT, "s:mrq")
    assert "Открытых запросов нет." in h.last_text()
    await h.press(STUDENT, "Закрытые")
    await h.press(STUDENT, "Лекция")
    assert "одобрен" in h.last_text()
    await h.press(STUDENT, "Назад")
    await h.press(STUDENT, "Семинар")
    assert "отклонён" in h.last_text() and "не было в списке" in h.last_text()

    foreign = await h.repo.create_request(other.id, lesson.id, "чужой")
    assert foreign is not None
    await h.click(STUDENT, f"mrqi:{foreign.id}")
    assert h.session.last("AnswerCallbackQuery").text == "Запрос не найден"
    assert [item.id for item in await h.repo.list_requests(status="open", student_id=student.id)] == []

    await h.text(GUEST, "/start")
    assert "📂 Мои запросы" not in h.buttons()
    await h.click(GUEST, "s:mrq")
    assert h.session.last("AnswerCallbackQuery").text == "Эта функция доступна только верифицированным студентам."


async def test_student_can_cancel_an_open_request(h: Harness):
    student = await h.repo.create_student("Сидоров Сидор", 2023, "2026-09-01", SUPER)
    marker = await h.repo.create_student("Отмечающий Марк", 2023, "2026-09-01", SUPER)
    await h.repo.bind_telegram(student.id, STUDENT)
    await h.repo.bind_telegram(marker.id, MARKER)
    await h.repo.set_role(marker.id, "marker")
    event = await h.repo.create_event("Лекция", "mandatory", "2026-09-02", None, None, MARKER)

    await h.text(STUDENT, "/menu")
    await h.click(STUDENT, "s:nreq")
    await h.press(STUDENT, "Текущий")
    await h.press(STUDENT, "Лекция")
    await h.press(STUDENT, "Далее")
    await h.text(STUDENT, "ошибся")
    await h.click(STUDENT, "s:mrq")
    await h.press(STUDENT, "Лекция")
    assert "Отменить запрос" in h.buttons()
    await h.press(STUDENT, "Отменить запрос")
    assert "Отменить запрос?" in h.last_text()
    await h.press(STUDENT, "Да, отменить")
    assert "отменён" in h.last_text()
    assert h.session.last("AnswerCallbackQuery").text == "Отменено"
    assert await h.repo.count_open_requests() == 0
    assert not await h.repo.has_open_request(student.id, event.id)
    assert any("отменил запрос" in m for m in h.session.messages_to(MARKER))

    await h.text(MARKER, "/menu")
    await h.click(MARKER, "s:req")
    await h.press(MARKER, "Обработанные")
    assert any("↩️" in label and "Лекция" in label for label in h.buttons())
    await h.press(MARKER, "Лекция")
    assert "отменён" in h.last_text()
    await h.press(MARKER, "Назад")
    await h.click(MARKER, f"rqa:{((await h.repo.list_requests(status=None, student_id=student.id))[0]).id}")
    assert h.session.last("AnswerCallbackQuery").text == "Запрос уже обработан."

    await h.text(STUDENT, "/menu")
    await h.click(STUDENT, "s:nreq")
    await h.press(STUDENT, "Текущий")
    assert any("Лекция" in label and not label.startswith("⏳") for label in h.buttons())


async def test_removed_student_keeps_own_attendance(h: Harness):
    student = await h.repo.create_student("Бывший Борис", 2023, "2026-09-01", SUPER)
    await h.repo.bind_telegram(student.id, STUDENT)
    await h.repo.remove_student(student.id, "2026-10-01")
    await h.text(STUDENT, "/start")
    assert "👤 Моя посещаемость" in h.buttons()
    assert "не верифицированы" not in h.last_text()
    assert not any("Новое занятие" in b for b in h.buttons())
    await h.click(STUDENT, "s:my")
    assert "Бывший Борис" in h.last_text()
    await h.text(GUEST, "/start")
    await h.click(GUEST, "s:att")
    await h.press(GUEST, "Бывший")
    assert "Бывший Борис" in h.last_text()


async def test_same_name_does_not_create_a_second_card(h: Harness):
    student = await h.repo.create_student("Иванов Иван", 2023, "2026-09-01", SUPER)
    await h.repo.remove_student(student.id, "2026-10-01")
    await h.text(SUPER, "/start")
    await h.click(SUPER, "s:stu")
    await h.press(SUPER, "➕ Добавить")
    await h.text(SUPER, "Иванов Иван")
    assert "среди удалённых" in h.last_text()
    assert len(await h.repo.list_students(active_only=False)) == 1
    await h.press(SUPER, "Восстановить")
    restored = await h.repo.get_student(student.id)
    assert restored.is_active and restored.left_on is None


async def test_student_picker_filter(h: Harness):
    for name in ("Антонов Антон", "Борисов Борис", "Антипов Пётр"):
        await h.repo.create_student(name, 2023, "2026-09-01", SUPER)
    await h.text(GUEST, "/start")
    await h.click(GUEST, "s:att")
    assert len([b for b in h.buttons() if "pk:att:" in h.buttons()[b]]) == 3
    await h.text(GUEST, "анти")
    picks = {t: d for t, d in h.buttons().items() if d.startswith("pk:att:")}
    assert list(picks) == ["Антипов Пётр"]
    assert "найдено 1" in h.last_text()


async def test_only_chief_admin_can_wipe_and_must_type_the_word(h: Harness):
    chief = await h.repo.create_student("Главный Админ", 2023, "2026-09-01", SUPER)
    admin = await h.repo.create_student("Обычный Админ", 2023, "2026-09-01", SUPER)
    await h.repo.bind_telegram(chief.id, 40)
    await h.repo.bind_telegram(admin.id, 41)
    await h.repo.set_role(chief.id, "chief_admin")
    await h.repo.set_role(admin.id, "admin")
    await h.repo.create_event("Лекция", "mandatory", "2026-09-01", "10:00", None, SUPER)
    await h.repo.db.set_system("markers_group_id", "-100")
    backup = await h.db.backup(prefix="before_wipe")
    version = await h.db.user_version()

    await h.text(41, "/start")
    assert not any("Очистить все данные" in text for text in h.buttons())
    await h.click(41, "s:wip")
    assert h.session.last("AnswerCallbackQuery").text == "Недостаточно прав для этого действия."
    assert len(await h.repo.list_students()) == 2

    await h.text(40, "/start")
    assert any("Очистить все данные" in text for text in h.buttons())
    await h.click(40, "w:2")
    assert "первое предупреждение" in h.session.last("AnswerCallbackQuery").text
    assert "Очистить все данные" in h.last_text()
    assert backup.exists()

    await h.press(40, "Я понимаю")
    assert "безвозвратно" in h.last_text()
    await h.press(40, "Отмена")
    assert len(await h.repo.list_students()) == 2
    assert await h.db.get_system("markers_group_id") == "-100"

    await h.press(40, "Очистить все данные")
    await h.press(40, "Я понимаю")
    await h.press(40, "Всё равно")
    assert "СТЕРЕТЬ" in h.last_text()
    await h.text(40, "удалить")
    assert "не то слово" in h.last_text()
    assert len(await h.repo.list_students()) == 2

    await h.text(40, "стереть")
    assert any("Все данные удалены" in text for text in h.session.messages_to(40))
    assert any("Все данные бота стёрты" in text for text in h.session.messages_to(SUPER))
    assert await h.repo.list_students(active_only=False) == []
    assert await h.repo.list_events() == []
    assert await h.db.get_system("markers_group_id") is None
    assert not backup.exists()
    assert await h.db.user_version() == version
    assert h.config.superadmin_id == SUPER
    assert not any("Очистить все данные" in text for text in h.buttons())

    await h.text(SUPER, "/menu")
    assert any("Очистить все данные" in text for text in h.buttons())
    assert "🛠 Сервис" in h.buttons()


async def test_students_screens_go_back_one_step(h: Harness):
    await h.text(SUPER, "/start")
    await h.click(SUPER, "s:stu")
    await h.press(SUPER, "➕ Добавить")
    assert h.buttons()["⬅️ Назад"] == "s:stu"
    await h.press(SUPER, "Назад")
    assert "В группе" in h.last_text()

    await h.press(SUPER, "➕ Добавить")
    await h.text(SUPER, "Новый Студент")
    assert h.buttons()["⬅️ Назад"] == "stua"
    await h.press(SUPER, "Назад")
    assert "ФИО студента" in h.last_text()
    await h.text(SUPER, "Новый Студент")
    await h.text(SUPER, "2024")
    assert h.buttons()["⬅️ Назад"] == "stby"
    await h.press(SUPER, "Назад")
    assert "Год поступления" in h.last_text()
    await h.text(SUPER, "2024")
    await h.press(SUPER, "Пропустить")
    assert h.buttons()["⬅️ Назад"] == "stbd"
    await h.press(SUPER, "Назад")
    assert "Направление" in h.last_text()
    await h.press(SUPER, "Пропустить")
    await h.press(SUPER, "Пропустить")
    assert h.buttons()["⬅️ Назад"] == "stbt"
    await h.press(SUPER, "Назад")
    assert "тфилин" in h.last_text()
    await h.press(SUPER, "Пропустить")
    await h.press(SUPER, "Пропустить")
    assert h.buttons()["⬅️ Назад"] == "stbg"
    await h.press(SUPER, "Назад")
    assert "иудаики" in h.last_text()
    await h.press(SUPER, "Меню")

    await h.click(SUPER, "s:stu")
    await h.press(SUPER, "Импорт списком")
    assert h.buttons()["⬅️ Назад"] == "s:stu"
    await h.text(SUPER, "Иванов Иван, 2023")
    assert h.buttons()["⬅️ Назад"] == "stui"
    await h.press(SUPER, "Другая дата учёта")
    assert h.buttons()["⬅️ Назад"] == "stip"
    await h.press(SUPER, "Назад")
    assert "Будет добавлено" in h.last_text()
    await h.press(SUPER, "Назад")
    assert "Пришлите список" in h.last_text()
    await h.text(SUPER, "Иванов Иван, 2023")
    await h.press(SUPER, "Добавить 1")

    await h.press(SUPER, "Список")
    await h.press(SUPER, "Иванов")
    await h.press(SUPER, "Ссылка верификации")
    assert "start=v_" in h.last_text()
    assert h.buttons()["⬅️ Назад"].startswith("stc:")
    await h.press(SUPER, "Назад")
    assert "не привязан" in h.last_text()
    await h.press(SUPER, "Имя")
    assert h.buttons()["⬅️ Назад"].startswith("stc:")
    await h.press(SUPER, "Назад")
    assert "Иванов Иван" in h.last_text()
    await h.press(SUPER, "Удалить из группы")
    assert h.buttons()["⬅️ Назад"].startswith("stc:")
    await h.press(SUPER, "Назад")
    assert "Иванов Иван" in h.last_text()
    await h.press(SUPER, "Занятия")
    assert any("К карточке" in label for label in h.buttons())
    await h.press(SUPER, "Все месяцы")
    assert any("К занятиям" in label for label in h.buttons())


async def test_marker_looks_up_name_by_nick_and_nick_by_name(h: Harness):
    ivan = await h.repo.create_student("Иванов Иван", 2023, "2026-09-01", SUPER)
    await h.repo.create_student("Петров Пётр", 2023, "2026-09-01", SUPER)
    left = await h.repo.create_student("Сидоров Сидор", 2023, "2026-09-01", SUPER)
    marker = await h.repo.create_student("Отмечающий Марк", 2023, "2026-09-01", SUPER)
    await h.repo.bind_telegram(ivan.id, 50)
    await h.repo.bind_telegram(left.id, 51)
    await h.repo.bind_telegram(marker.id, MARKER)
    await h.repo.set_role(marker.id, "marker")
    await h.repo.remove_student(left.id, "2026-10-01")
    await h.repo.touch_user(50, "ivan_beats", "Ivan", "Ivanov")
    await h.repo.touch_user(51, None, "Sidor", None)

    await h.text(GUEST, "/start")
    assert "🔎 Ник и ФИО" not in h.buttons()
    await h.click(GUEST, "s:who")
    assert h.session.last("AnswerCallbackQuery").text == "Недостаточно прав для этого действия."
    await h.repo.touch_user(GUEST, "guest_nick", "Guest", None)

    await h.text(MARKER, "/start")
    await h.press(MARKER, "Ник и ФИО")
    assert "Напишите ник, id или ФИО" in h.last_text()
    await h.text(MARKER, "@Ivan_Beats")
    assert "Иванов Иван" in h.last_text() and "@ivan_beats" in h.last_text()
    assert 'href="tg://user?id=50"' in h.last_text()
    await h.text(MARKER, "https://t.me/ivan_beats")
    assert "Иванов Иван" in h.last_text()
    await h.text(MARKER, "ivan_beats")
    assert "Иванов Иван" in h.last_text()
    await h.text(MARKER, "Иванов Иван")
    assert "@ivan_beats" in h.last_text() and 'href="tg://user?id=50"' in h.last_text()
    await h.text(MARKER, "Петров")
    assert "Петров Пётр" in h.last_text() and "Telegram не привязан" in h.last_text()
    assert "tg://user" not in h.last_text()
    await h.text(MARKER, "Сидоров")
    assert "удалён" in h.last_text() and "ник не известен" in h.last_text()
    assert 'href="tg://user?id=51"' in h.last_text()
    await h.text(MARKER, "@guest_nick")
    assert "не привязан" in h.last_text() and "Иванов" not in h.last_text()
    assert 'href="tg://user?id=99"' in h.last_text()
    await h.text(MARKER, "@nobody_here")
    assert "не найден" in h.last_text()
    await h.text(MARKER, "Неттакого")
    assert "Студента «Неттакого» нет." in h.last_text()
    await h.text(MARKER, "50")
    assert "По id" in h.last_text() and "Иванов Иван" in h.last_text() and "@ivan_beats" in h.last_text()
    assert 'href="tg://user?id=50"' in h.last_text()
    await h.text(MARKER, "51")
    assert "Сидоров Сидор" in h.last_text() and "ник не известен" in h.last_text()
    assert 'href="tg://user?id=51"' in h.last_text()
    await h.text(MARKER, "99")
    assert "не привязан" in h.last_text() and 'href="tg://user?id=99"' in h.last_text()
    bound = await h.repo.create_student("Без ника Борис", 2023, "2026-09-01", SUPER)
    await h.repo.bind_telegram(bound.id, 77)
    await h.text(MARKER, "77")
    assert "Без ника Борис" in h.last_text() and "ник не известен" in h.last_text()
    await h.text(MARKER, "123456789")
    assert "Пользователь" in h.last_text() and "не найден" in h.last_text()
    await h.text(MARKER, "0")
    assert "Такого id нет." in h.last_text()
