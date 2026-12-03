# ogo-cleaner

WordPress-плагін OGO Cleaner. Код у `ogo-media-cleaner/`, готові ZIP у `dist/`.

[ZIP 1.46.0](dist/ogo-cleaner-1.46.0.zip) групує URL з Search Console,
показує некоректні адреси та готує попередній перегляд правила 301.

[ZIP 1.45.0](dist/ogo-cleaner-1.45.0.zip) додає п’яту партію зовнішніх
посилань на 60 доменів і ручну перевірку вставок.

[ZIP 1.44.1](dist/ogo-cleaner-1.44.1.zip) прибирає сторінку й імпорт
платних статей з адмінки та зберігає захист під час очищення.

[ZIP 1.44.0](dist/ogo-cleaner-1.44.0.zip) додає реєстр платних статей і
четверту партію зовнішніх посилань на 33 домени.

[ZIP 1.43.0](dist/ogo-cleaner-1.43.0.zip) оновлює звичайні посилання третьої
партії на 32 домени й позначає розпізнані вставки для ручної перевірки.

[ZIP 1.42.0](dist/ogo-cleaner-1.42.0.zip) оновлює атрибути другої партії
зовнішніх посилань на 36 доменів за статусами з ревізії.

[ZIP 1.41.0](dist/ogo-cleaner-1.41.0.zip) закриває звичайні посилання
на Facebook та позначає вбудовані пости й відео для ручної перевірки.

[ZIP 1.40.0](dist/ogo-cleaner-1.40.0.zip) закриває звичайні посилання
на Telegram та позначає вбудовані об’єкти для ручної перевірки.

[ZIP 1.39.0](dist/ogo-cleaner-1.39.0.zip) додає очищення посилань
за вибраною завершеною ревізією Міралінкс.

[ZIP 1.38.0](dist/ogo-cleaner-1.38.0.zip) оновлює атрибути першої
погодженої партії зовнішніх посилань, зі статусами з аудиту.

[ZIP 1.37.0](dist/ogo-cleaner-1.37.0.zip) відновлює старі YouTube-вставки
через шорткод `[embed]` і показує джерело у Flash-звіті.

[ZIP 1.36.0](dist/ogo-cleaner-1.36.0.zip) додає аудит зовнішніх посилань
в опублікованих статтях з ознаками реклами та станом `rel`.

[ZIP 1.35.0](dist/ogo-cleaner-1.35.0.zip) додає «Flash — видалення плеєрів».

[ZIP 1.34.0](dist/ogo-cleaner-1.34.0.zip) додає «Вибір 2010 — головна → Рейтинги».
[CSV для Redirection](dist/ogo-vybir2010-301.csv) містить лише дві форми головної.

[ZIP 1.33.0](dist/ogo-cleaner-1.33.0.zip) додає «Не знайдено (404)». Режим
зіставляє адреси з експортованого ZIP або CSV Search Console з посиланнями
в опублікованих матеріалах WordPress і формує звіт із джерелами.

[ZIP 1.32.0](dist/ogo-cleaner-1.32.0.zip) додає «Корреспондент.net» з такими
самими правилами для `target` і `rel`, як у «ТСН».

[ZIP 1.31.0](dist/ogo-cleaner-1.31.0.zip) оновлює очищення архівних посилань, додає
«Сегодня» і «ТСН» та переносить завершені операції до «Журналів завершених очищень».

База сайту: `ogo2023_ogo`; префікс таблиць **`wp_`**. Плагін визначає префікс через `$wpdb->prefix`.

Карта проєкту «Наш регіон»: [docs/nashregion.md](docs/nashregion.md).

Функціональні перевірки (PHP CLI):

```sh
php tests/horoscope.php
php tests/garden.php
php tests/gazeta.php
php tests/pets.php
php tests/dim.php
php tests/nashregion.php
php tests/woman.php
php tests/audit.php
php tests/editorial.php
php tests/legacy.php
php tests/missing.php
php tests/external.php
php tests/source-links.php
php tests/coverage.php
php tests/flash.php
php tests/site-links.php
php tests/source-batch.php
php tests/miralinks-cleanup.php
php tests/telegram-links.php
php tests/facebook-links.php
node tests/audit-js.cjs
node tests/admin-js.cjs
```

Карта «Жіночого клубу»: [docs/woman.md](docs/woman.md).

Ревізія старих посилань: [docs/audit.md](docs/audit.md).

Інтеграційний тест ревізії запускається окремо на чистій тестовій інсталяції
WordPress з активованим плагіном, адміністратором `audit_admin` і базою
`ogo_audit_test`; він створює тестові записи. Встановіть URL тестового сайту
`https://ogo.ua`, заблокуйте зовнішні HTTP-запити (`WP_HTTP_BLOCK_EXTERNAL`)
та вимкніть WP Cron. Не використовуйте робочу базу сайту.

```sh
OGO_TEST_WP_ROOT=/path/to/test-wordpress php tests/audit-wordpress.php
```

Погоджені заміни з ревізії: [docs/editorial.md](docs/editorial.md).

Для перевірки нового режиму замін у тій самій ізольованій базі:

```sh
OGO_TEST_WP_ROOT=/path/to/test-wordpress php tests/editorial-wordpress.php
```

Розпізнавання пошкоджених старих адрес статей: [docs/legacy.md](docs/legacy.md).
Інтеграційний тест на тій самій ізольованій тестовій інсталяції:

```sh
OGO_TEST_WP_ROOT=/path/to/test-wordpress php tests/legacy-wordpress.php
```

Очищення архівних посилань і посилань на відсутні статті описано в [docs/missing.md](docs/missing.md).

```sh
OGO_TEST_WP_ROOT=/path/to/test-wordpress php tests/missing-wordpress.php
```

Версія 1.26.1 спрощує таблицю підтверджень у `assets/admin.js`.
Спрацювання Defender на 1.26.0 не підтверджене як хибне; перевірка вихідного
коду та збіг SHA-256 не замінюють перевірки Microsoft Defender.

Ревізія реклами за Excel-списком: [docs/external.md](docs/external.md).

```sh
OGO_TEST_WP_ROOT=/path/to/test-wordpress php tests/external-wordpress.php
```

У 1.27.1 список Міралінкс виправлено: тільки 31 видимий аркуш,
2 215 ID. Приховані аркуші повністю виключені. Потрібна нова ревізія.

Окремий плагін лише для ревізії: [OGO Miralinks Audit](docs/miralinks-standalone.md),
код `ogo-miralinks-audit/`, ZIP `dist/ogo-miralinks-audit-1.0.0.zip`.

Якщо Defender блокує JavaScript плагіна, для ревізії можна отримати
ті самі 2 215 текстів через [SELECT-only SQL](dist/ogo-miralinks-visible-export.sql):
phpMyAdmin → SQL → виконати запит → експортувати результат як CSV.
Запит не читає anons і не змінює дані. Це поточний шлях отримання даних,
поки причина спрацювання Defender на admin.js/scan.js не встановлена.

Після уточнення, що зовнішні посилання в погоджених статтях є рекламними,
підготовлено [готове SQL-очищення та відкат за CSV (6)](docs/miralinks-cleanup.md).
Обробляє лише основний текст; оригінали зберігаються, зміни після експорту
не перезаписуються. Вихідні тексти статей у репозиторій не включені.

Доступ для редакторів: [docs/editor-access.md](docs/editor-access.md).
Релізи: OGO cleaner 1.28.0 та OGO Miralinks Audit 1.1.0.

Правила історичного очищення Рівненської газети описано в [docs/gazeta.md](docs/gazeta.md).
Інтеграційний тест перевіряє звіти й відкат усіх завершених операцій:

```sh
OGO_TEST_WP_ROOT=/path/to/test-wordpress php tests/gazeta-wordpress.php
```
