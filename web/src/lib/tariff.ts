/**
 * Публічні тарифи платформи для сторінки «Тарифи» (П-8). Публічна частина не звертається до сервера,
 * тому цифри тут, а не з API. Мають збігатися з налаштуваннями сервера за замовчуванням
 * PLATFORM_FEE_PER_T і PLATFORM_WELCOME_FREE_MONTHS (server/config/settings.py) — це перевіряє тест
 * server/billing/test_tariffs.py. Рішення 29.12.2026, docs/monetization.md.
 */
export const FEE_PER_T = 10;
export const WELCOME_FREE_MONTHS = 1;
