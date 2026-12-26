import asyncio
import logging
from aiohttp import web
from aiogram import Bot

from config import config
from service.nalog import create_simple_receipt
from misc import day_word, suffix, send_to_user, _send_error_file
from service.remna import remna
from database import database

from .payment_misc import kb, ref_kb, WebhookData

logger = logging.getLogger(__name__)
_background_tasks: set[asyncio.Task] = set()


async def _run_receipt_task(bot: Bot, month: int, user_id: str, sub_count: int, amount: float) -> None:
    try:
        await create_simple_receipt(
            month=month,
            user_id=user_id,
            sub_count=sub_count,
            amount=amount,
            bot=bot
        )
    except Exception as e:
        logger.exception(f"Ошибка при фоновом формировании чека для пользователя {user_id}")
        await _send_error_file(
            e,
            bot=bot,
            caption=f"Ошибка при фоновом формировании чека (user_id={user_id}): {type(e).__name__}: {e}"
        )


async def yookassa_webhook(request: web.Request):
    bot: Bot = request.app["bot"]
    started_processing = False
    processed_ok = False
    payment_id: str | None = None

    try:
        data = WebhookData(**(await request.json()))
        logger.info(f"Получен вебхук: {data}")

        payment = data.object

        if data.event != "payment.succeeded":
            return web.Response(text="ignored")

        payment_id = payment.id
        if not await database.payment.try_start_processing(payment_id):
            return web.Response(text="ignored")
        started_processing = True

        user_id = data.object.metadata.user_id
        username = data.object.metadata.username
        month = data.object.metadata.month
        remna_username = data.object.metadata.remna_username
        amount = data.object.amount.value
        income_amount = data.object.income_amount.value
        promo_id = data.object.metadata.promo_id
        promo_code = data.object.metadata.promo_code
        promo_type = data.object.metadata.promo_type
        promo_value = data.object.metadata.promo_value

        logger.info(f"Успешный платёж {payment.id} от пользователя {username}")

        ref_bonus_days = 0
        promo_bonus_days = promo_value if (promo_type == "bonus_days" and promo_value) else 0
        sub_count = 1
        ref_subs: list[str] = []

        user = await database.users.get_user(user_id)
        has_payed_sub = bool(user and user.has_payed_sub)
        should_grant_ref = bool(
            user and user.referral_from and config.subscription.ref_bonus_days and not has_payed_sub
        )

        emoji = '<tg-emoji emoji-id="5258165702707125574">⭐️</tg-emoji>'

        if should_grant_ref:
            ref_bonus_days = config.subscription.ref_bonus_days
            ref_subs = await remna.user_name(user.referral_from)

        total_bonus_days = ref_bonus_days + promo_bonus_days

        log_parts: list[str] = []
        add_parts: list[str] = []
        if ref_bonus_days and ref_subs:
            log_parts.append(f" + {ref_bonus_days} {day_word(ref_bonus_days)} за пользователя {ref_subs[0]}")
            add_parts.append(
                f" + {ref_bonus_days} {day_word(ref_bonus_days)} за пользователя "
                f"<a href='tg://user?id={user.referral_from}'>{ref_subs[0]}</a>"
            )
        elif ref_bonus_days:
            log_parts.append(f" + {ref_bonus_days} {day_word(ref_bonus_days)} по реферальной программе")
            add_parts.append(f" + {ref_bonus_days} {day_word(ref_bonus_days)} по реферальной программе")

        if promo_bonus_days and promo_code:
            log_parts.append(f" + {promo_bonus_days} {day_word(promo_bonus_days)} по промокоду {promo_code}")
            add_parts.append(f" + {promo_bonus_days} {day_word(promo_bonus_days)} по промокоду {promo_code}")

        log_add_text = "".join(log_parts)
        add_text = "".join(add_parts)

        if not remna_username:
            sub = await remna.create_user(
                username=username, 
                tg_id=str(user_id),
                month=int(month),
                days=total_bonus_days,
                traffic=config.subscription.base_traffic, 
                device_limit=config.subscription.base_devices,
                squad_uuid=config.subscription.base_squad_uuid
            )
            text = f"Ваша подписка на {month} месяц{suffix[month]}{log_add_text}:\n\n{sub}"
            logger.info(f"Подписка {username} на {month} месяц{suffix[month]} удачно создана")
            for_log_text = 'подписку'

        else:
            usernames: list[str] = []
            one = True

            if has_payed_sub:
                emoji = '<tg-emoji emoji-id="5258185631355378853">⭐️</tg-emoji>'

            if remna_username.startswith("$"):
                one = False
                sub_count = int(remna_username.removeprefix("$"))
                current_subs = await remna.user_name(tg_id=user_id)
                usernames = current_subs[:sub_count]
            else:
                usernames.append(remna_username)

            if not usernames:
                logger.warning(
                    f"У пользователя {username} ({user_id}) не найдено подписок для массового продления "
                    f"(payment_id={payment_id}), создаём новую подписку"
                )
                sub = await remna.create_user(
                    username=username,
                    tg_id=str(user_id),
                    month=int(month),
                    days=total_bonus_days,
                    traffic=config.subscription.base_traffic,
                    device_limit=config.subscription.base_devices,
                    squad_uuid=config.subscription.base_squad_uuid
                )
                text = f"Ваша подписка на {month} месяц{suffix[month]}{log_add_text}:\n\n{sub}"
                for_log_text = 'подписку'
            else:
                sub_name = usernames[-1]
                for target_username in usernames:
                    sub_name = await remna.update_user(
                        username=target_username,
                        month=int(month),
                        days=total_bonus_days,
                        traffic=config.subscription.base_traffic,
                        device_limit=config.subscription.base_devices,
                        squad_uuid=config.subscription.base_squad_uuid
                    )
                    await database.notifications.create_or_update(username=target_username, notify_days=None)
                    
                    text = f"Подписка {sub_name} продлена на {month} месяц{suffix[month]}{log_add_text}!"
                    logger.info(text)
                
                for_log_text = f'продление подписки {sub_name}'

                if not one:
                    text = f"Ваши подписки продлены на {month} месяц{suffix[month]}{log_add_text}!"
                    emoji = '<tg-emoji emoji-id="5280962371207077415">💎</tg-emoji>'
                    for_log_text = f'продление {len(usernames)} подписок'

        if promo_id is not None:
            await database.promocodes.record_payment_usage(
                promo_id=promo_id,
                telegram_id=user_id,
                payment_id=payment_id
            )

        await database.users.activate_sub(user_id)
        await database.payment.mark_processed(payment_id)
        processed_ok = True

        if should_grant_ref:
            try:
                for ref_username in ref_subs:
                    await remna.update_user(
                        username=ref_username,
                        days=ref_bonus_days
                    )

                await database.users.update_ref_count(user.referral_from)

                ref_text = f'Вы получили {ref_bonus_days} {day_word(ref_bonus_days)} ко всем вашим подпискам за пользователя {username}'
                await send_to_user(
                    bot=bot,
                    user=user.referral_from,
                    text=ref_text,
                    kb=ref_kb
                )
            except Exception as ref_err:
                logger.exception(
                    f"Ошибка начисления реферального бонуса пользователю {user.referral_from} "
                    f"(payment_id={payment_id})"
                )
                await _send_error_file(
                    ref_err,
                    bot=bot,
                    caption=(
                        f"Ошибка начисления реф. бонуса "
                        f"(referrer={user.referral_from}, buyer={user_id}, payment_id={payment_id}): "
                        f"{type(ref_err).__name__}: {ref_err}"
                    )
                )

        await send_to_user(
            bot=bot,
            user=user_id,
            text=text, 
            kb=kb
        )

        a_link = f'<a href="tg://user?id={user_id}">' if username.isdigit() else f'<a href="tg://resolve?domain={username}">'

        log_text = f'{emoji} Пользователь {a_link}<b>{username}</b></a> оплатил {for_log_text} на {month} месяц{suffix[month]}{add_text}!\n\n'\
        f'<tg-emoji emoji-id="5258336354642697821">⚡️</tg-emoji> Сумма оплаты: {amount} руб.\n'\
        f'<tg-emoji emoji-id="5357069174512303778">✅</tg-emoji> Сумма с учётом комиссии: {income_amount} руб.'

        if config.telegram.log_chat_id:
            await bot.send_message(
                chat_id=config.telegram.log_chat_id,
                message_thread_id=config.telegram.log_payment_topic_id,
                text=log_text,
                parse_mode='HTML'
            )

        logger.info(f'Пользователь {username} оплатил {for_log_text} на {month} месяц{suffix[month]}{log_add_text}!')

        if config.nalogo.active:
            task = asyncio.create_task(
                _run_receipt_task(
                    bot=bot,
                    month=month,
                    user_id=str(user_id),
                    sub_count=sub_count,
                    amount=amount
                )
            )
            _background_tasks.add(task)
            task.add_done_callback(_background_tasks.discard)

        return web.Response(text="ok")

    except Exception as e:
        if started_processing and not processed_ok and payment_id:
            await database.payment.reset_processing(payment_id)
        logger.exception("Ошибка вебхука")
        await _send_error_file(
            e,
            bot=bot,
            caption=f"Ошибка вебхука YooKassa (payment_id={payment_id}): {type(e).__name__}: {e}"
        )
        return web.Response(status=500, text="error")