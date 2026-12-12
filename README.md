# KizilBypass

Приложение для Windows, которое собирает в одном месте три вещи: zapret (Flowseal, winws2 через WinDivert), WireSock Secure Connect с WARP-конфигами и GoodCheck для перебора стратегий. Своя задача у KizilBypass одна: запускать эти программы в нужном порядке, не мешать им конфликтовать и не терять состояние, если что-то упало посреди перебора.

Версия: `kizilbypass/__init__.py`, поле `__version__`.

## Режимы

### Простой

- При каждом запуске открывается простой режим. Сохранённый `ui_mode` читается только для кнопок переключения внутри сессии, стартовый режим всегда простой.
- Кнопка питания включает сохранённый способ: связку (стратегия Zapret, DPI-пресет WireSock, тип `kind`: `ws`, `zapret` или оба). Если способ ещё не сохранялся, берутся текущие настройки: стратегия из вкладки Zapret и `ws_dpi_preset`.
- «Проверить способы»:
  - уровень quick: 18 кандидатов из `combined.simple_candidates`, включая Zapret-only с `ws_key=""`;
  - уровень full: 102 кандидата из `combined.full_candidates`;
  - если quick дал ноль откликов, автоматически добираются недостающие кандидаты из full (`missing_candidates`);
  - если все кандидаты дали 0, лучший не выбирается (`best_candidate` не возвращает нулевой вариант), текущий способ не меняется.
- Во время проверки кнопка недоступна сама и блокируется логикой, пока реально включён VPN/zapret (шапка статуса показывает запущенное).
- Прогресс детерминированный: сигнал `progress(done, total, label)`, полоса и текст «Проверено N из M (P%)».

### Ручной

Тот же интерфейс, что был до простого режима:

- Zapret: список стратегий, ручной запуск `winws2`, остановка, служба Windows (установка, удаление, статус), настройки Game Filter и портов, YouTube WebSocket.
- GoodCheck: запуск проверки на выбранном движке (zapret2, zapret1/winws, GoodbyeDPI, ByeDPI), чеклист, применение лучшей стратегии. Перед проверкой состояние Zapret/WireSock сохраняется снимком и восстанавливается после (`snapshot_state` / `restore_snapshot` в `combined.py`).
- WireSock + WARP: профили WireSock (список, импорт/экспорт/удаление `.conf`), connect/disconnect/status, встроенные и внешние службы, настройки службы, DPI-пресеты и маски, генератор WARP.
- Zapret + WireSock: пресеты совместного запуска и совместный probe.
- Диагностика: сбор состояния служб, драйверов и процессов, исправления (TCP timestamps, зависший WinDivert, лишние службы обхода), очистка кэша Discord.
- Лог внизу: очистка, сохранение, переход в папку данных.

## Порядок совместного запуска

Главная нетривиальная часть кода - `combined.start_combined`. Порядок фиксированный, обратный даёт конфликты драйверов:

1. Проверка конфликтов (`check_conflicts`). Предупреждения пишутся в лог, запуск не прерывается.
2. WireSock: импорт профиля при необходимости, применение DPI-маски к профилю (`set_profile_dpi`: экспорт, правка, delete+import), connect. Если тот же профиль уже подключён, сначала disconnect, потом переподключение с новой маской.
3. Endpoint туннеля читается из профиля и добавляется в пользовательское исключение zapret (`ipset-exclude-user.txt`) до старта winws2. Иначе winws2 видит UDP туннеля как трафик для «починки» и ломает его.
4. Zapret: в простом режиме всегда `zapret_mode="manual"` (процесс winws2 от GUI). В ручном возможен режим службы.

Остановка - в обратном порядке (`stop_combined`): сначала Zapret, потом WireSock. При этом WireSock отключается только если `wiresock.is_connected()` реально вернул True: на машине без туннеля вызов CLI disconnect висит до таймаута и простой режим навсегда остаётся в «выключаю».

`zapret_mode` допускает три значения: `manual` (процесс), `service` (служба Windows, без админа откат на manual), `auto` (служба, если установлена и стратегия совпала, иначе ручной процесс).

## Как работает перебор способов

`combined.probe_matrix`:

1. Снимается снимок исходного состояния (был ли запущен Zapret, подключён ли WireSock, какой профиль активен, его endpoint).
2. Включается изоляция теста: WireSock переводится на per-app split (`AllowedApps` только для тестового curl), виртуальный адаптер запрашивается только если адаптер `WireSock Virtual Adapter` реально существует. `--interface` для изоляции не используется: на живой машине он не обходит прозрачный LWF-перехват.
3. Создаётся клон рабочего профиля. Все перестановки DPI пишутся только в клон, исходный профиль не трогается.
4. На каждого кандидата: стоп Zapret, для `kind=zapret` WireSock не подключается вообще (мёртвый туннель иначе хоронит оценку рабочей стратегии), для остальных - disconnect, DPI в клон, `wait_connected` с повторами connect (свежим службам нужен прогрев), при необходимости старт Zapret, замер чеклиста тестовым curl. Счёт - число ответов не `000`.
5. В `finally` на каждого кандидата и в общем: стоп Zapret, disconnect, удаление клона, снятие изоляции, восстановление снимка.

Замер делается `goodcheck.Checker` по URL из чеклиста (обрезка до `url_limit`, по умолчанию 25, таймаут на запрос настраивается).

## Подготовка пустой машины

`bootstrap.py` нужен, чтобы приложение не падало на ПК, где WireSock впервые ставят ради него:

- `ensure_wiresock_services`: проверяет встроенные или внешние службы; полурабочая пара служб (одна RUNNING, вторая нет) чинится остановкой и запуском. Рабочей считается только пара, где обе службы RUNNING (`wiresock.services_healthy`: embedded/external/broken/none).
- `ensure_profile`: ищет профиль по цепочке - активный в WireSock, сохранённый в настройках (`warp_profile_name`), любой существующий в WireSock, импортируемый из `.conf` на диске. Нет ничего - генерируется новое WARP-устройство (`warp.generate`) и импортируется.
- Перед каждой CLI-операцией WireSock зовётся `guard`: выбирается источник (встроенные или внешние службы), закрывается GUI WireSock, если оно запущено и держит соединение.

## Фоновая модель и интерфейс

Весь ввод-вывод вынесен из UI-потока:

- `TaskWorker(QRunnable)` в `QThreadPool`, сигналы `WorkerSignals` привязаны к окну (parent=self), иначе после сборки мусора воркеры ловили "Signal source has been deleted".
- Состояние UI снимается на главном потоке до запуска задачи (`_capture_ui_state`), в воркер передаются только значения.
- Шапка статуса обновляется каждые 5 секунд фоновой задачей `header_status`: Zapret (установлен/состояние службы/ручной процесс/процесс winws2), WireSock (подключён, профиль, DPI), плюс DPI-пресет активного профиля. На её основе простой режим пассивно синхронизирует питание.
- Watchdog простого режима: если busy длится дольше 90 секунд, ожидание снимается по фактическому состоянию шапки, а не по завершению задачи.

UI на PySide6 (`qtgui.py`, основной) и Tkinter (`gui.py`, запасной, `KIZILBYPASS_GUI=tk`). Бэкенд (`combined`, `bootstrap`, `wiresock`, `zapret_mgr`, `warp`, `goodcheck`, `diag`) от GUI не зависит: запуск winws2 и колбэки передаются вызывающим (`_combined_callbacks`).

## Данные на диске

В замороженном виде данные лежат рядом с exe в `KizilBypass-data/`: `settings.json`, логи, WARP-конфиги, рабочие копии zapret и WireSock. При первом запуске там же создаётся структура, старые данные из LOCALAPPDATA мигрируют. Синхронизация бандла при старте не зависит от времени сборки PyInstaller: сверка по SHA-256 относительных имён и размеров, дозапись недостающих файлов, без сноса занятых файлов служб.

`settings.json` в корне проекта при запуске из исходников - локальный файл настроек, в git не попадает.

## Сборка

Нужно: Python 3.10, PySide6, PyInstaller, cryptography.

```powershell
py -m pip install PySide6 PyInstaller cryptography
py -m PyInstaller KizilBypass.spec --noconfirm
```

Результат: `dist\KizilBypass.exe`, около 76 МБ, окно без консоли.

В `KizilBypass.spec` нельзя ставить `collect_all("PySide6")`: тянет все модули Qt, exe выходит на ~280 МБ и ломается раскладка плагинов. Вместо этого точечные hidden-imports `QtWidgets`/`QtGui`/`QtCore`, плагины и бинарники подтягивают хуки PyInstaller. `cryptography` собирается через `collect_all`, нужен X25519 для генерации ключей WARP.

Запуск из кода без сборки:

```powershell
py -m pip install PySide6 cryptography
py main.py
```

Для запуска из исходников нужны локальные копии бинарников в `assets/` (см. ниже).

## Структура кода

| Файл | Ответственность |
|---|---|
| `main.py` | Точка входа, выбор Qt/Tk |
| `kizilbypass/qtgui.py` | Основной GUI: простой и ручной режимы, фон, шапка, админ-перезапуск |
| `kizilbypass/gui.py` | Запасной GUI на Tkinter |
| `kizilbypass/combined.py` | Совместный запуск Zapret+WireSock, пресеты, probe, снимки и восстановление |
| `kizilbypass/bootstrap.py` | Подготовка машины: службы, поиск/генерация профиля |
| `kizilbypass/wiresock.py` | CLI WireSock: профили, connect/disconnect, DPI профиля, службы, изоляция теста |
| `kizilbypass/zapret_mgr.py` | Стратегии, служба zapret, списки, проверка версии Flowseal |
| `kizilbypass/warp.py` | Регистрация устройства Cloudflare WARP, генерация `.conf` |
| `kizilbypass/goodcheck.py` | Запуск GoodCheck и замеров, корневой каталог бандла |
| `kizilbypass/diag.py` | Диагностика и исправления |
| `kizilbypass/paths.py` | Пути, portable-данные, распаковка бандлов при первом запуске |
| `kizilbypass/settings.py`, `kizilbypass/util.py` | Настройки; запуск без консоли, проверка админа, перезапуск через UAC |
| `KizilBypass.spec` | Сборка PyInstaller |

## Сторонние компоненты

KizilBypass не содержит переписанных копий этих программ. Они лежат в `assets/` локально, запускаются как внешние процессы и службы, а в git попадают только текстовые стратегии zapret и чеклисты GoodCheck.

- **zapret, автор bol-van** - https://github.com/bol-van/zapret . В бандле версия 2.0.0 ([`.service/version.txt`](assets/zapret/.service/version.txt)). Лицензия MIT, текст в `assets/zapret/LICENSE.txt` (bol-van, 2016-2026).
- **zapret-discord-youtube, Flowseal** - https://github.com/Flowseal/zapret-discord-youtube . Стратегии `general*.bat`, списки, служба и скрипты вокруг zapret. Copyright Flowseal, 2024-2026, лицензия MIT в том же файле.
- **WinDivert, автор Basil Zakharov (basil00)** - https://github.com/basil00/WinDivert . Драйвер перехвата трафика для winws2. Лицензия на выбор LGPLv3 или GPLv2. Бинарники в бандле без изменений.
- **WireSock Secure Connect, компания WireSock** - службы `WireSockAppService` и `WireSockConnectService`, CLI `wiresock-connect-cli.exe`, адаптер и драйверы. Проприетарная EULA производителя: `assets/wiresock/license/wiresock_eula.rtf`. Исходников WireSock в проекте нет, только вызовы его CLI и служб.
- **GoodCheck и его движки** - в `assets/goodcheck/` лежат готовые программы, которые GoodCheck запускает сам:
  - ByeDPI / `ciadpi.exe`, стратегия `[Rudimentary]`;
  - GoodbyeDPI / `goodbyedpi.exe` и стратегии в `Strategies/GoodbyeDPI/`;
  - zapret1 / `winws.exe` в `Zapret1/zapret-winws/`;
  - curl (`curl.exe`, `libcurl`) в `Curl/`, нужен для замеров.
  У каждой программы своя лицензия её автора. KizilBypass их не модифицирует.
- **Cloudflare WARP** - `warp.py` регистрирует устройство через API Cloudflare и собирает `.conf` для WireSock. Приватный ключ генерируется локально (X25519 из cryptography), в Cloudflare уходит только запрос регистрации. Сам сервис и его условия принадлежат Cloudflare.
- **PySide6/Qt** - основной GUI, лицензии Qt (LGPL/GPL/коммерческая на выбор). **cryptography** - ключи для WARP. **PyInstaller** - только сборка.

Исходники zapret и WinDivert по условиям их лицензий доступны по ссылкам выше. В `assets/zapret/LICENSE.txt` есть прямое указание на это требование для WinDivert.

## Что не попадает в git

См. `.gitignore`: `build/`, `dist/`, бинарники в `assets/wiresock/`, `assets/goodcheck/`, `assets/zapret/bin/`, локальные распаковки `wiresock/` и `zapret/`, `zapret-data/`, `KizilBypass-data/`, `settings.json`, логи, `__pycache__`.

Без этих файлов исходники не запустятся как есть: нужны либо локальные копии в `assets/`, либо собранный exe.

## Практические ограничения

- Служба zapret, ручной запуск `winws2` и операции со службами WireSock требуют прав администратора. Кнопка «Режим админа» в шапке перезапускает приложение через UAC; если права уже есть, кнопка неактивна.
- Zapret и WireSock ставят свои драйверы перехвата. Одновременно жить они могут только в порядке из `start_combined`: сначала туннель, потом исключение endpoint, потом winws2. При ручном подключении WireSock запущенный Zapret останавливается принудительно, иначе `connect` висит или падает молча.
- Проверка способов реально поднимает и останавливает Zapret и WireSock по кругу. На время перебора сеть будет дёргаться, а чужой трафик при недоступной изоляции теста может уйти через тестовый туннель.
