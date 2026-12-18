"""/start (with verification deep link), /menu, /help, navigation."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from config import Config
from database.queries import Repo
from handlers.common import render_student_picker, respond, show_main
from keyboards.main import back_kb
from middlewares import build_actor
from services.audit import audit
from services.roles import LEVEL_ADMIN, LEVEL_ASSIGNING_MARKER, LEVEL_CHIEF_ADMIN, LEVEL_MARKER, Actor
from states import PickSG
from utils.callbacks import NAV_CANCEL, NAV_MAIN, NOOP, SEC_AUTHOR, SEC_HELP
from utils.formatting import esc
from utils.telegram import answer_callback

router = Router(name="start")

VERIFY_PREFIX = "v_"


async def _verify(message: Message, token: str, repo: Repo, config: Config, actor: Actor) -> str:
    result = await repo.redeem_verification(token, actor.telegram_id)
    if result.code == "missing":
        return "Ссылка не найдена. Попросите отмечающего прислать новую."
    if result.code == "used":
        return "Эта ссылка уже использована или отозвана. Попросите отмечающего прислать новую."
    if result.code == "inactive":
        return "Студент по этой ссылке больше не числится в группе."
    if result.code == "taken":
        return "К этому студенту уже привязан другой Telegram-аккаунт. Обратитесь к отмечающему."
    if result.code in {"linked_removed", "linked_other"} and result.student is not None:
        if result.code == "linked_removed":
            return (
                f"Ваш Telegram привязан к удалённой карточке «{esc(result.student.full_name)}». "
                "Попросите восстановить её: новая карточка не получит старую историю посещений."
            )
        return (
            f"Ваш аккаунт уже привязан к студенту «{esc(result.student.full_name)}». "
            "Чтобы перепривязать, обратитесь к отмечающему."
        )
    student = result.student
    if student is None:
        return "Ссылка не найдена. Попросите отмечающего прислать новую."
    new_actor = await build_actor(repo, config, actor.telegram_id)
    await audit(
        repo,
        new_actor,
        "verification.done",
        entity_type="student",
        entity_id=student.id,
        студент=student.full_name,
        telegram_id=actor.telegram_id,
    )
    return f"✅ Готово! Вы подтверждены как <b>{esc(student.full_name)}</b>."


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    repo: Repo,
    config: Config,
    actor: Actor | None,
) -> None:
    await state.clear()
    payload = (command.args or "").strip()
    if payload.startswith(VERIFY_PREFIX) and actor is not None:
        notice = await _verify(message, payload[len(VERIFY_PREFIX) :], repo, config, actor)
        await message.answer(notice)
        actor = await build_actor(repo, config, actor.telegram_id)
    await show_main(message, actor, config, repo)


@router.message(Command("menu"))
async def cmd_menu(message: Message, state: FSMContext, repo: Repo, config: Config, actor: Actor | None) -> None:
    await show_main(message, actor, config, repo, state)


def help_text(actor: Actor | None, config: Config | None = None) -> str:
    level = actor.level if actor else 0
    parts = [
        "ℹ️ <b>Как пользоваться ботом</b>",
        "",
        "• <b>Посещаемость студентов</b> — выберите студента и месяц, чтобы увидеть процент и список занятий. Доступно всем.",
        "• <b>Отчёт за текущий месяц</b> — Excel по текущему (ещё не закрытому) месяцу.",
        "• <b>Отчёт за прошлый месяц</b> — Excel по последнему закрытому месяцу.",
        "• <b>Месяцы и отчёты</b> — список месяцев, сводка и Excel по любому периоду.",
        "• Процент = (посещённые обязательные + посещённые свободные + пропуски по уважительной причине) / все обязательные занятия периода. "
        "Свободные занятия, на которые студент не пришёл, не учитываются, кроме дней больничного: они засчитываются как посещение. "
        "Процент может быть выше 100.",
    ]
    if actor is not None and actor.is_linked:
        parts += [
            "• <b>Моя посещаемость</b> — статистика за текущий месяц. На экране три кнопки: все месяцы, прошлый или текущий и меню.",
            "• <b>Запрос отмечающему</b> — если вас забыли отметить: выберите одно или несколько занятий и напишите сообщение.",
            "• <b>Мои запросы</b> — открытые и уже рассмотренные запросы на отметку. "
            "Открытый запрос можно отменить, если он отправлен по ошибке.",
        ]
    else:
        parts.append("• Чтобы бот знал, кто вы, попросите у отмечающего одноразовую ссылку верификации и перейдите по ней.")
    if level >= LEVEL_MARKER:
        parts += [
            "",
            "<b>Отмечающему</b>",
            "• <b>Новое занятие</b> — из шаблона или вручную, на сегодня или задним числом. "
            "Если дата позже конца закрытого месяца и раньше сегодня, бот спрашивает: добавить в закрытый месяц "
            "(занятие станет последним) или оставить в текущем. "
            "После создания откроется экран отметки: нажмите на студента — появится ✅, повторно — снимется.",
            "• <b>Занятия</b> — все занятия, можно открыть любое и поменять отметки, название, дату, тип.",
            "• <b>Месяцы и отчёты</b> — месяц заканчивается тем занятием, которое вы отметите как последнее. Там же можно переименовать период или открыть его обратно.",
            "• <b>Запросы</b> — сообщения студентов «меня забыли отметить»: отметить или отклонить. "
            "В одном сообщении может быть несколько занятий, каждое рассматривается отдельно. "
            "Студент может отменить запрос, пока его не рассмотрели. Отменённый остаётся в обработанных.",
            "• <b>Больничные и отпросы</b> — пропуски за период считаются посещёнными. "
            "Больничный и отпрос можно оставить открытыми и закрыть позже. "
            "Сначала список делится на открытые и закрытые, внутри него можно оставить все записи, только больничные или только отпросы. Запись можно отменить.",
            "• <b>Ник и ФИО</b> — по нику или id узнать ФИО, по ФИО узнать ник. "
            "Ник известен, если человек хотя бы раз писал боту. "
            "«Написать» открывает чат по id и работает без ника.",
            "• <b>Студенты</b> — одноразовая ссылка верификации. Привязанные отмечены ✅. "
            "Нажмите на студента, чтобы выдать ссылку или отвязать текущий Telegram и сразу получить новую. "
            "Отвязать можно того, кто ниже вас по роли. Админ и выше может отвязать и свою карточку. "
            "Роль снимется, посещаемость останется.",
            "• <b>Сообщение</b> — написать тем, кто открывал бота. Можно отметить несколько групп: "
            "все, гости, роли, направление, группа иудаики, молитва и год поступления. "
            "Сообщение получат все, кто входит хотя бы в одну выбранную группу.",
        ]
    if level >= LEVEL_ASSIGNING_MARKER:
        parts += [
            "",
            "<b>Назначающему отмечающему и выше</b>",
            "• <b>Студенты</b> — добавить по одному или списком («Иван Иванов, 2023» в каждой строке), изменить, удалить. "
            "На карточке кнопка «Занятия» ставит и снимает отметки, а у привязанного можно отвязать Telegram и сразу получить новую ссылку.",
            "• <b>Роли</b> — назначить/снять роль тем, кто ниже вас. Назначающий отмечающий назначает отмечающих. Главные роли можно передать.",
        ]
    if level >= LEVEL_ADMIN:
        logs_target = "логи бота" if (config is not None and not config.use_proxy) else "логи бота и mihomo"
        parts += [
            "",
            "<b>Админу и выше</b>",
            "• <b>Статистика бота</b> — сколько человек писали боту и сколько из них верифицированы.",
            f"• <b>Логи контейнеров</b> — {logs_target}: всё сохранённое, текущий, прошлый или позапрошлый запуск, либо с указанной даты до сейчас. "
            "Если журнал длиннее лимита Telegram, придёт несколько частей zip: сложите их в одну папку и откройте .zip.",
        ]
    if level >= LEVEL_CHIEF_ADMIN:
        parts += [
            "",
            "<b>Главному админу и суперадмину</b>",
            "• <b>Очистить все данные</b> — стереть студентов, занятия и остальные записи, как при первом запуске. "
            "Файл настроек не меняется. Перед удалением два предупреждения и слово СТЕРЕТЬ.",
        ]
    if actor is not None and actor.is_superadmin:
        parts += [
            "",
            "<b>Суперадмину</b>",
            "• <b>Журнал действий</b> — кто, когда и с какими правами что сделал.",
            "• <b>Группа с копией посещаемости</b> — добавьте бота в группу отмечающих и отправьте там /bindgroup. "
            "Excel со всеми периодами обновляется сам и остаётся в чате, если бот недоступен.",
            "• <b>Группа бэкапов</b> — добавьте бота в группу и отправьте там /backup_here. "
            "Архив базы уходит туда раз в час, без звука, и только если данные изменились. В личку — кнопкой в сервисе.",
        ]
    return "\n".join(parts)


@router.message(Command("help"))
async def cmd_help(message: Message, actor: Actor | None, config: Config | None = None) -> None:
    await message.answer(help_text(actor, config), reply_markup=back_kb())


@router.callback_query(F.data == SEC_HELP)
async def cb_help(cb: CallbackQuery, actor: Actor | None, config: Config | None = None) -> None:
    await answer_callback(cb)
    from utils.telegram import safe_edit

    await safe_edit(cb.message, help_text(actor, config), back_kb())


AUTHOR_TEXT = (
    "✍️ <b>Автор</b>\n\n"
    "Бота сделал Аарон Мамонов.\n"
    'Telegram: <a href="https://t.me/AaronisheBeats">@AaronisheBeats</a>'
)


@router.callback_query(F.data == SEC_AUTHOR)
async def cb_author(cb: CallbackQuery) -> None:
    await respond(cb, AUTHOR_TEXT, back_kb())


@router.callback_query(F.data.in_({NAV_MAIN, NAV_CANCEL}))
async def cb_main(cb: CallbackQuery, state: FSMContext, repo: Repo, config: Config, actor: Actor | None) -> None:
    await show_main(cb, actor, config, repo, state)


@router.callback_query(F.data == NOOP)
async def cb_noop(cb: CallbackQuery) -> None:
    await answer_callback(cb)


# ------------------------------------------------------- shared student picker


@router.callback_query(F.data.startswith("pkp:"))
async def cb_picker_page(cb: CallbackQuery, state: FSMContext, repo: Repo) -> None:
    _, ctx, page = cb.data.split(":", 2)
    data = await state.get_data()
    if data.get("pick_ctx") != ctx:
        await answer_callback(cb, "Список устарел, откройте раздел заново.", show_alert=True)
        return
    await render_student_picker(cb, state, repo, page=int(page))


@router.message(PickSG.filter, F.text)
async def picker_filter(message: Message, state: FSMContext, repo: Repo) -> None:
    query = (message.text or "").strip()
    await state.update_data(pick_query=query[:40] or None)
    await render_student_picker(message, state, repo, page=0)
