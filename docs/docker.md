# Запуск платформи в Docker

**Docker** — програма, яка запускає кожну частину платформи в окремому «контейнері» (ізольованій міні-системі). Не треба окремо встановлювати PostgreSQL, Python і Node.js: Docker сам завантажить усе потрібне. Одна команда запускає три частини:

| Частина | Що це | Адреса на комп'ютері |
| --- | --- | --- |
| `db` | база даних PostgreSQL 17 | `localhost:5433` (для програм на кшталт pgAdmin) |
| `server` | сервер Django | http://localhost:8000, адмінка — http://localhost:8000/admin/ |
| `web` | кабінети Next.js | http://localhost:3000 |

Опис запуску — у файлі `docker-compose.yml` у корені проєкту, а як зібрати кожну частину — у `server/Dockerfile` і `web/Dockerfile`.

Звичний спосіб (два вікна терміналу, див. `CLAUDE.md`) теж працює далі. Docker — додатковий варіант, не заміна.

## 1. Що потрібно один раз

1. **Docker Desktop** для Windows (https://www.docker.com/products/docker-desktop/). Зараз він не встановлений — встановлюйте лише тоді, коли вирішите перейти на Docker. Після встановлення Docker Desktop має бути запущений (значок кита біля годинника).
2. **Файл `.env` у корені проєкту** — той самий, що вже є. Docker бере з нього назву бази, користувача, пароль і секретний ключ Django (`DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DJANGO_SECRET_KEY`). Нічого дописувати не треба: адресу бази всередині Docker (`db`) підставляє `docker-compose.yml`.

## 2. Запуск

У терміналі, у корені проєкту (папка `Шлях`):

```
docker compose up
```

Перший запуск довгий (5–10 хвилин): Docker завантажує PostgreSQL, Python, Node.js і встановлює пакети. Далі — кілька секунд.

Коли в терміналі з'явиться `Ready` від `web` і `Starting development server` від `server`, відкрийте http://localhost:3000.

- Сервер сам застосовує міграції (зміни структури бази) при кожному старті.
- Зміни в коді підхоплюються самі, перезапускати не треба. Якщо раптом ні — `Ctrl+C` і знову `docker compose up`.
- Якщо змінився `server/requirements.txt` або `web/package.json` (нові пакети) — запускайте з перезбиранням: `docker compose up --build`.

**Зупинити:** `Ctrl+C` у тому ж вікні або `docker compose down` з іншого. Дані бази зберігаються в томі `db-data` (сховище Docker) і нікуди не зникають.

> Увага: `docker compose down -v` **видаляє базу** разом із томом. Використовуйте лише тоді, коли свідомо хочете почати з чистої бази.

## 3. Демо-дані

Поки платформа запущена, у **другому** вікні терміналу (у корені проєкту) виконайте по черзі:

```
docker compose exec server python manage.py load_demo_tracking
docker compose exec server python manage.py load_demo_payments
docker compose exec server python manage.py load_demo_documents
```

- `load_demo_tracking` спершу сама завантажує демо-рейси, а з ними замовлення, компанії, автопарк і точки; потім додає GPS-точки машин у дорозі.
- `load_demo_payments` — резерви оплат і підписи приймання для демо-рейсів.
- `load_demo_documents` — документи компаній для черги акредитації.

Порядок важливий: команди рейсів (`load_demo_trips`, `load_demo_tracking`) перестворюють демо-рейси, тож оплати після них треба завантажити заново.

Вхід в адмінку для оператора (один раз створити користувача):

```
docker compose exec server python manage.py createsuperuser
```

## 4. Перенесення наявної бази в Docker

Зараз база `shliakh` працює в PostgreSQL, встановленому прямо на Windows. Щоб перенести її разом із даними:

1. **Зробити копію старої бази** (PowerShell, у корені проєкту; пароль — `DB_PASSWORD` з `.env`, програма спитає його):
   ```
   & "C:\Program Files\PostgreSQL\17\bin\pg_dump.exe" -Fc -h localhost -p 5432 -U shliakh -d shliakh -f shliakh.dump
   ```
   Вийде файл `shliakh.dump` — повна копія бази з усіма даними. **Не додавайте його в Git** (не комітьте); тримайте лише в себе й видаліть після перенесення.
2. **Запустити лише базу в Docker:**
   ```
   docker compose up -d db
   ```
3. **Перенести копію в контейнер і відновити:**
   ```
   docker compose cp shliakh.dump db:/tmp/shliakh.dump
   docker compose exec db pg_restore -U shliakh -d shliakh --clean --if-exists --no-owner /tmp/shliakh.dump
   ```
   (Тут `shliakh` — значення `DB_USER` і `DB_NAME` з `.env`; якщо там інші, підставте їх.)
4. **Запустити все:** `docker compose up`. Сервер застосує нові міграції, якщо такі є.
5. **Скани документів** (папка `server/media`) переносити не треба: Docker бере їх просто з папки проєкту.

Стару базу на Windows можна залишити як запасну. Обидві працюють одночасно: стара — на порту 5432, Docker — на 5433. Але звичайний запуск без Docker (`runserver`) дивиться в стару базу, а `docker compose` — у нову, тож дані в них розійдуться. Варто вибрати один спосіб.

## 5. Якщо щось не працює

| Що видно | Причина й що робити |
| --- | --- |
| `port is already allocated` для 8000 або 3000 | Уже запущено сервер або кабінети звичайним способом. Зупиніть їх (`Ctrl+C` у тих вікнах). |
| `password authentication failed` | Том бази створено з іншим паролем, ніж зараз у `.env`. PostgreSQL бере пароль лише при першому створенні тому. Поверніть старий пароль у `.env` або (втрачаючи дані Docker-бази) `docker compose down -v`. |
| `DisallowedHost` у логах сервера | Кабінети звертаються до сервера за адресою, якої немає в `DJANGO_ALLOWED_HOSTS`. У `docker-compose.yml` там уже є `server`; перевірте, що файл не змінено. |
| Зміни в коді кабінетів не видно | `Ctrl+C`, потім `docker compose up`. |

## 6. Перед виходом в інтернет

Поточний запуск (`runserver`, `next dev`, ці Dockerfile) — **лише для розробки на своєму комп'ютері**. Вихід в інтернет — окреме рішення Сергія. Нижче — що вже зроблено в коді й що треба налаштувати на сервері.

### 6.1. Що вмикається само

Досить у `.env` сервера написати `DJANGO_DEBUG=False` — і Django сам вмикає захист для роботи в інтернеті (`server/config/settings.py`, розділ «Захист для роботи в інтернеті»):

- перенаправлення `http://` → `https://`;
- кукі входу й CSRF (захист від підроблених запитів) — лише через HTTPS;
- **HSTS** на рік, з піддоменами: браузер запам'ятовує «цей сайт — лише через HTTPS». Увага: швидко вимкнути не вийде, браузери пам'ятатимуть до кінця строку. Для першого запуску можна поставити менший строк (`DJANGO_SECURE_HSTS_SECONDS=3600`), а коли все працює — повернути рік;
- демо-вхід «Увійти як…» вимкнено (`server/api/auth_views.py`), `reset_demo` не запускається.

Локальна розробка не змінюється: без `DJANGO_DEBUG` у `.env` діє режим розробки.

**Перевірка:** на сервері `python manage.py check --deploy --fail-level WARNING` має показати `no issues`. Те саме з тестовими значеннями перевіряє CI на кожен пуш (`.github/workflows/ci.yml`, крок «Production settings»).

Одне попередження вимкнено свідомо: **`security.W021` (HSTS preload)** — це запис домену в список браузерів «лише HTTPS» назавжди, окремо подається на hstspreload.org. Рішення власника домену, а не налаштування за замовчуванням. Якщо вирішите — `DJANGO_SECURE_HSTS_PRELOAD=True`.

### 6.2. Змінні середовища для робочого сервера

Пишуться у `.env` на сервері (не в Git). Секрети — нові, не ті, що на комп'ютері розробника.

| Змінна | Обов'язково | Що це | Приклад / за замовчуванням |
| --- | --- | --- | --- |
| `DJANGO_DEBUG` | так | `False` — робочий режим | за замовчуванням `True` (розробка) |
| `DJANGO_SECRET_KEY` | так | новий випадковий ключ, ≥ 50 символів | `python -c "import secrets; print(secrets.token_urlsafe(64))"` |
| `DJANGO_ALLOWED_HOSTS` | так | адреса сайту, без `localhost` і `*` | `shliakh.example.ua` |
| `CSRF_TRUSTED_ORIGINS` | так | `https://` адреса кабінетів | `https://shliakh.example.ua` |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT` | так | база даних; новий пароль; база не відкрита в інтернет | `localhost`, `5432` |
| `DJANGO_SECURE_PROXY_SSL_HEADER` | за nginx — так | звідки Django знає, що запит прийшов по HTTPS | `HTTP_X_FORWARDED_PROTO,https` |
| `DJANGO_SECURE_SSL_REDIRECT` | ні | перенаправлення на HTTPS | `True` при `DEBUG=False` |
| `DJANGO_SESSION_COOKIE_SECURE`, `DJANGO_CSRF_COOKIE_SECURE` | ні | кукі лише через HTTPS | `True` при `DEBUG=False` |
| `DJANGO_SECURE_HSTS_SECONDS` | ні | строк HSTS, секунд | `31536000` (рік) при `DEBUG=False`, інакше `0` |
| `DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS` | ні | HSTS і для піддоменів | `True` при `DEBUG=False` |
| `DJANGO_SECURE_HSTS_PRELOAD` | ні | див. 6.1 | `False` |
| `DJANGO_USE_X_FORWARDED_HOST` | ні | брати адресу сайту із заголовка проксі | `False` |
| `DJANGO_TRUSTED_PROXIES` | ні | свої проксі (nginx, Next.js), яким віримо в `X-Forwarded-For`: за ним рахується IP для захисту від перебору. Адреси або мережі через кому. Якщо Next.js в окремому контейнері — додайте його мережу | `127.0.0.1,::1` |
| `DJANGO_CACHE_URL` | для кількох процесів — так | спільний кеш лічильників захисту від перебору. При `gunicorn -w 2+` — `dbcache://shliakh_cache` і один раз `python manage.py createcachetable` | `locmemcache://` (пам'ять одного процесу) |
| `DJANGO_MEDIA_SERVE` | за nginx — так | хто віддає файли після перевірки прав: `django`, `nginx`, `sendfile` (див. 6.3) | `django` |
| `DJANGO_MEDIA_ACCEL_PREFIX` | ні | internal-адреса nginx для файлів | `/protected-media/` |
| `DJANGO_MEDIA_ROOT` | ні | де лежать завантажені файли | `server/media` |
| `DJANGO_STATIC_ROOT` | ні | куди `collectstatic` складає статичні файли адмінки | `server/staticfiles` |
| `EMAIL_HOST` | так | SMTP-сервер пошти (запрошення колег, листи про помилки). Порожньо — листи лише друкуються в консоль, і `check --deploy` скаже про це помилкою | `smtp.example.ua` |
| `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | за потреби | порт і вхід на SMTP | `587`, порожньо |
| `EMAIL_USE_TLS` / `EMAIL_USE_SSL` | ні | шифрування (лише одне з двох) | `True` / `False` |
| `EMAIL_TIMEOUT` | ні | скільки секунд чекати пошту | `10` |
| `DEFAULT_FROM_EMAIL` | так | від кого листи платформи | `noreply@shliakh.example.ua` |
| `SERVER_EMAIL` | ні | від кого листи про помилки | як `DEFAULT_FROM_EMAIL` |
| `DJANGO_ADMINS` | бажано | кому надсилати листи про помилки сервера (500), через кому | `ops@shliakh.example.ua` |
| `DJANGO_LOG_FILE` | бажано | файл журналу (до 10 МБ, 5 старих копій) | `/var/log/shliakh/django.log`; порожньо — лише консоль |
| `DJANGO_LOG_LEVEL` | ні | докладність журналу Django | `INFO` |
| `DJANGO_SILENCED_SYSTEM_CHECKS` | ні | які попередження `check --deploy` не показувати | `security.W021` |
| `PLATFORM_FEE_PER_T` | ні | плата платформи із замовника, грн за тонну | `10` |
| `PLATFORM_WELCOME_FREE_MONTHS` | ні | пільговий період для нового замовника (0 грн/т), місяців; `0` — вимкнено | `1` |
| `BACKUP_DIR` | бажано | куди `manage.py backup` кладе копії; інший диск, не той, де база (`docs/backup.md`) | `server/backups` |
| `BACKUP_KEEP_DAILY` | ні | щоденні копії: скільки днів лишати (стара назва — `BACKUP_KEEP`) | `14` |
| `BACKUP_KEEP_MONTHLY` | ні | щомісячні копії (перша копія місяця): скільки місяців лишати | `6` |
| `BACKUP_CLOUD_DIR` | бажано | папка, яку синхронізує хмара (Google Drive для комп'ютера); туди кладеться зашифрована друга копія; порожньо — вимкнено | `G:\Мій диск\shliakh-backups` |
| `BACKUP_ENCRYPTION_KEY` | для `BACKUP_CLOUD_DIR` — так | пароль шифрування хмарних копій (щонайменше 16 символів); зберігати ще й окремо, без нього копію не відновити | згенерувати (`docs/backup.md`) |
| `PG_BIN_DIR` | ні | папка з `pg_dump` / `pg_restore`, якщо їх немає в PATH | Windows: `C:\Program Files\PostgreSQL\17\bin` |
| `INTEGRATION_REGISTRY_BACKEND` | ні | звідки брати дані ЄДР для «Заповнити з ЄДР» і «Перевірити в ЄДР»: `stub` (не підключено) або `youscore` (див. `docs/integrations.md`, розділ 2.1) | `stub` |
| `YOUSCORE_API_KEY` | для `youscore` — так | ключ YouScore API; без нього реєстр вважається не підключеним, сервер працює далі | порожньо |
| `YOUSCORE_API_URL`, `YOUSCORE_TIMEOUT` | ні | адреса YouScore API і скільки секунд чекати відповіді | `https://api.youscore.com.ua`, `10` |

### 6.3. Скани документів і фото (`media/`)

Папка `media/` (свідоцтва ТЗ, посвідчення водіїв, документи компаній, фото з рейсів — персональні дані) **ніколи не віддається напряму**, навіть у розробці. Кожен файл — лише через адресу, яка спершу перевіряє права:

| Хто | Адреса | Правило |
| --- | --- | --- |
| Кабінет: документи компанії | `/api/company-documents/<id>/file/` | лише своя компанія |
| Кабінет: скани автопарку | `/api/tractors/<id>/scan/<поле>/` (так само `trailers`, `drivers`) | лише свій перевізник |
| Кабінет: фото з журналу рейсу | `/api/trip-events/<id>/photo/` | лише учасники рейсу (замовник, перевізник, відправник, одержувач) |
| Адмінка | `/admin/files/<шлях>` | лише оператор платформи (`is_staff`) |

Чужому користувачеві відповідь — «не знайдено», ніби файлу немає. В адмінці всі посилання на файли самі ведуть на `/admin/files/…` (сховище `server/config/storage.py`), класи адмінки для цього не змінювали. PDF і картинки відкриваються у вкладці, усе інше (напр. SVG, де може бути скрипт) — лише завантажується файлом.

**Хто віддає сам файл** (`DJANGO_MEDIA_SERVE`):

- `django` (за замовчуванням) — Django читає файл і віддає. Для розробки й невеликого навантаження.
- `nginx` — Django лише перевіряє права й відповідає заголовком `X-Accel-Redirect`, а файл віддає nginx (швидше, не займає Django). Потрібна internal-локація — ззовні вона недоступна:

  ```nginx
  server {
      listen 443 ssl;
      server_name shliakh.example.ua;
      # ssl_certificate ... (Let's Encrypt)

      client_max_body_size 12m;            # скани до 10 МБ

      # файли після перевірки прав у Django; ззовні адреса не відкривається
      location /protected-media/ {
          internal;
          alias /srv/shliakh/server/media/;  # = DJANGO_MEDIA_ROOT, зі слешем у кінці
      }
      location /static/ { alias /srv/shliakh/server/staticfiles/; }   # collectstatic

      # адмінка — напряму в Django (gunicorn)
      location /admin/ {
          proxy_pass http://127.0.0.1:8000;
          proxy_set_header Host $host;
          proxy_set_header X-Forwarded-Proto $scheme;   # перезаписати, не додавати
          proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;  # IP відвідувача для захисту від перебору
      }
      # кабінети й /api — у Next.js (він сам передає /api і /t у Django)
      location / {
          proxy_pass http://127.0.0.1:3000;
          proxy_set_header Host $host;
          proxy_set_header X-Forwarded-Proto $scheme;
          proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
          # HSTS для сторінок кабінетів (Django ставить його лише на свої відповіді); строк — як DJANGO_SECURE_HSTS_SECONDS
          add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
      }
      # НЕ додавати location /media/ — прямої роздачі бути не повинно
  }
  server { listen 80; server_name shliakh.example.ua; return 301 https://$host$request_uri; }
  ```

  Заголовок `X-Accel-Redirect` проходить і через Next.js (`/api/...` → Django → Next.js → nginx): nginx обробляє його від будь-якого сервера, на який передав запит.
- `sendfile` — те саме для Apache (`mod_xsendfile`, `XSendFile On`, `XSendFilePath /srv/shliakh/server/media`), Caddy чи lighttpd: Django ставить заголовок `X-Sendfile` з повним шляхом до файлу.

### 6.4. Що ще зробити на сервері

1. **HTTPS** — сертифікат (безкоштовний Let's Encrypt) на nginx; `DJANGO_SECURE_PROXY_SSL_HEADER=HTTP_X_FORWARDED_PROTO,https`, а nginx має **перезаписувати** заголовок `X-Forwarded-Proto` (як у прикладі), інакше підробити його зможе будь-хто. Без цього заголовка й з `SECURE_SSL_REDIRECT` Django безкінечно перенаправлятиме на https.
2. **Не `runserver` і не `next dev`.** Django — через `gunicorn config.wsgi` (пакет `gunicorn` ще не додано в `requirements.txt` — окреме погодження), кабінети — `next build` + `next start`. Статичні файли адмінки: `python manage.py collectstatic` (складає в `DJANGO_STATIC_ROOT`, віддає nginx) — або пакет `whitenoise` (теж окреме погодження).
3. **Демо-вхід** вимкнено при `DEBUG=False`. Якщо для показу партнеру він потрібен — лише на окремій демо-базі без справжніх даних і за окремим паролем (зараз такого режиму немає).
4. **Окремі секрети**: новий `DJANGO_SECRET_KEY` і пароль бази. База — не відкрита в інтернет (без проброшеного порту 5432/5433).
5. **Резервні копії бази** і папки `media/` — до появи перших справжніх даних: щоденний `manage.py backup`, копії — на іншому диску й поза сервером. Докладно — `docs/backup.md`.
6. **Журнал**: `DJANGO_LOG_FILE` і `DJANGO_ADMINS` — щоб помилки сервера не губилися (див. 6.6).
7. **Моніторинг**: зовнішня служба перевіряє `/api/health/` (див. 6.5).

### 6.5. Перевірка стану сервера (`/api/health/`)

`GET /api/health/` — без входу, для служб моніторингу (UptimeRobot, Better Stack, Healthchecks тощо):

| Стан | Відповідь |
| --- | --- |
| усе гаразд | `200` `{"status": "ok", "db": true, "time": "2026-12-28T16:30:00+02:00"}` |
| база недоступна | `503` `{"status": "error", "db": false, "time": "…"}` |

Без версій пакетів і подробиць помилки — адреса відкрита всім. Відповідь не кешується.

Як налаштувати (на прикладі UptimeRobot, безкоштовний план):

1. Monitor Type — **HTTP(s)** (або «Keyword», слово `"ok"`).
2. URL — `https://shliakh.example.ua/api/health/` (публічна адреса через nginx/Next.js, по HTTPS: на `http://` Django відповість перенаправленням).
3. Інтервал — 5 хвилин; сповіщення — на пошту / Telegram адміністратора.

Якщо прийшла тривога: `503` — проблема з PostgreSQL (не запущений, закінчилось місце, змінився пароль); немає відповіді взагалі — не працює сам сервер, nginx або Next.js.

### 6.6. Номер помилки (`X-Request-ID`)

Кожна відповідь сервера має заголовок `X-Request-ID` — короткий номер запиту (12 символів, напр. `a233c4b4bf76`). Той самий номер стоїть у кожному рядку журналу цього запиту: `2026-12-28 16:29:07 ERROR [a233c4b4bf76] django.request: …`, і в листі адміністраторам про помилку (серед заголовків запиту — `HTTP_X_REQUEST_ID`).

- Якщо стався збій (помилка 500), користувач бачить людське повідомлення українською з цим номером — без технічних подробиць. Для `/api/…` це JSON `{"detail": "…", "request_id": "…"}`, для адмінки — проста сторінка. (Лише при `DJANGO_DEBUG=False`; у розробці Django показує повний звіт.)
- Підтримка шукає номер у журналі: `Select-String a233c4b4bf76 django.log` (Windows) або `grep a233c4b4bf76 /var/log/shliakh/django.log`.
- Якщо nginx уже ставить свій номер (`proxy_set_header X-Request-ID $request_id;`), Django бере його — тоді номер однаковий у журналах nginx і Django. Чужі чи небезпечні значення (пробіли, переведення рядка, задовгі) відкидаються й замінюються своїм.
