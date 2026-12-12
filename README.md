# KizilBypass

KizilBypass объединяет в одном приложении для Windows три инструмента обхода DPI и проверки доступности:

- **zapret** — стратегии `winws2` (процессный запуск и служба Windows);
- **WireSock Secure Connect** — туннели WireGuard/WARP с DPI-маскировкой (AmneziaWG-совместимые маски S/J/H);
- **GoodCheck** — автоматический перебор стратегий и замер отклика сервисов.

Поверх этого лежит собственный код проекта: Qt-интерфейс, менеджеры zapret и WireSock, генератор WARP-конфигов, объединённый запуск Zapret + WireSock, прощупывание (probe) и диагностика.

Версия приложения: см. `kizilbypass/__init__.py` (поле `__version__`).

## Что умеет приложение

### Простой режим

Открывается при каждом запуске, независимо от сохранённого режима.

- Большой тумблер-росток: семечко в почве в ВЫКЛ, по мере подключения растёт в ананас в ВКЛ (анимация на `QPropertyAnimation`, busy — полуросток, ошибка — увядший росток).
- ВКЛ ставит сохранённый лучший способ. Если проверка ещё не запускалась, берётся текущий: стратегия из настроек + DPI-пресет WireSock.
- Кнопка «Проверить способы»: простые тесты (быстрый набор, 18 кандидатов, включая Zapret-only) и полные тесты (102 кандидата). Если простые дали ноль откликов, автоматически запускаются полные. По ходу идёт прогресс с процентом и счётчиком.
- После ставки лучшего способа он сохраняется (`simple_last_*`, `simple_best_*` в настройках) и кнопка «Проверить способы» блокируется, пока VPN включён.
- Пассивная синхронизация с шапкой статуса: если VPN поднялся в фоне, росток дорастает до ананаса по факту подключения; одиночный ложный «выключено» от опроса CLI экран не гасит.
- Watchdog 90 секунд: если фоновая операция не завершилась, busy снимается по фактическому состоянию.

### Ручной режим

- Вкладка **Zapret (Flowseal)**: выбор стратегии `general*.bat`, ручной запуск/остановка `winws2`, установка и удаление службы Windows, настройки Game Filter, TCP/UDP-портов, режима YouTube WebSocket, обновление списков IPSET/hosts.
- Вкладка **GoodCheck**: запуск проверки по чеклисту, выбор движка (zapret2, zapret1/winws, GoodbyeDPI, ByeDPI), применение лучшей найденной стратегии. Перед GoodCheck исходное состояние (Zapret и WireSock) сохраняется в снимок и восстанавливается после.
- Вкладка **WireSock + WARP**: список профилей WireSock, подключение/отключение, импорт и экспорт `.conf`, установка встроенных служб или работа через внешние службы WireSock, настройки службы (split tunneling, killswitch, junk packets, reconnect и др.), DPI-пресеты и маскировка протокола.
- Генератор WARP `.conf`: регистрация устройства в Cloudflare, генерация ключевой пары, выбор DNS, endpoint, MTU, маршрутов, PersistentKeepalive, preshared key и DPI-пресета.
- Вкладка **Zapret + WireSock**: объединённый запуск с пресетами. Порядок жёсткий: сначала WireSock (DPI + connect), затем endpoint туннеля добавляется в исключения Zapret, затем стартует Zapret. Есть совместное прощупывание: probe работает на клоне профиля WireSock, исходный профиль не меняется, в конце состояние восстанавливается.
- Вкладка **Диагностика**: сбор отчёта по службам, драйверам и процессам, исправления (TCP timestamps, зависший WinDivert, конфликтующие службы), очистка кэша Discord.
- Общий лог внизу ручного режима, сохранение лога в файл, открытие папки данных.

### Шапка и служебное

- Живой статус одной строкой: Zapret (служба/ручной процесс/выкл), DPI Zapret, DPI WireSock, подключение WireSock и активный профиль. Обновление каждые 5 секунд.
- Кнопка **«Режим админа»**: перезапускает приложение с правами администратора через UAC (`ShellExecuteW runas`). Если права уже есть, кнопка неактивна и рядом написано «Администратор».
- Portable-данные: в замороженном exe всё хранится рядом с ним в папке `KizilBypass-data/` (настройки, логи, WARP-конфиги, рабочие копии zapret и WireSock). Старые данные из LOCALAPPDATA мигрируются автоматически.

### Подготовка пустой машины

Модуль `bootstrap.py` приводит чистую систему к рабочему состоянию:

- ищет активный, сохранённый или существующий профиль WireSock;
- импортирует `.conf`, если профиль ещё не в WireSock;
- генерирует WARP-устройство и конфиг, если профиля нет вообще;
- ставит или чинит встроенные службы WireSock, чинит полурабочую пару служб остановкой и запуском.

## Как запустить

Готовый вариант: `dist\KizilBypass.exe` после сборки (см. ниже). Отдельная установка не требуется.

Запуск из исходников (нужны локальные копии бинарников в `assets/`, см. раздел про репозиторий):

```powershell
py -m pip install PySide6 cryptography
py main.py
```

Старый Tkinter-интерфейс сохранён для отката: `KIZILBYPASS_GUI=tk`.

## Сборка

Требуется Python 3.10, PySide6 и PyInstaller:

```powershell
py -m pip install PySide6 PyInstaller cryptography
py -m PyInstaller KizilBypass.spec --noconfirm
# результат: dist\KizilBypass.exe (~76 МБ)
```

В `KizilBypass.spec` нельзя возвращать `collect_all("PySide6")`: это тянет все модули Qt и даёт exe на ~280 МБ с битой раскладкой плагинов. Используются точечные hidden-imports и хуки PyInstaller для `QtWidgets`/`QtGui`/`QtCore`. Cryptography собирается через `collect_all`, потому что нужен X25519 для генерации WARP-ключей.

## Структура репозитория

| Путь | Что это |
|---|---|
| `main.py` | Точка входа, выбирает Qt или Tk GUI |
| `kizilbypass/qtgui.py` | Основной интерфейс на PySide6: простой и ручной режимы, росток-тумблер, шапка статуса, кнопка админа |
| `kizilbypass/gui.py` | Старый интерфейс на Tkinter, оставлен как запасной |
| `kizilbypass/combined.py` | Объединённый Zapret + WireSock: пресеты, порядок запуска и остановки, снимки состояния, совместный probe |
| `kizilbypass/zapret_mgr.py` | Управление zapret: стратегии, служба, списки, проверка обновлений |
| `kizilbypass/wiresock.py` | Управление WireSock через CLI: профили, connect/disconnect, DPI профиля, встроенные и внешние службы |
| `kizilbypass/warp.py` | Регистрация устройства Cloudflare WARP и генерация `.conf` для WireSock |
| `kizilbypass/goodcheck.py` | Обёртка над GoodCheck: запуск, парсинг, применение лучших стратегий |
| `kizilbypass/bootstrap.py` | Подготовка пустой машины: службы WireSock, поиск и импорт профиля, генерация WARP при отсутствии |
| `kizilbypass/diag.py` | Диагностика и исправления |
| `kizilbypass/paths.py` | Пути приложения и portable-данных, распаковка бандлов при первом запуске |
| `kizilbypass/settings.py`, `util.py` | Настройки и служебные утилиты (запуск процессов без окон консоли, проверка админа, перезапуск через UAC) |
| `KizilBypass.spec` | Конфигурация сборки PyInstaller |
| `assets/zapret/*.bat`, `assets/zapret/lists/*.txt` | Стратегии и списки zapret (текстовые файлы) |
| `assets/goodcheck/CheckLists/*.txt` | Чеклисты GoodCheck |
| `assets/pineapple.*` | Иконка приложения |

## Что лежит в git, а что нет

В git: исходный код проекта, текстовые стратегии и списки zapret, чеклисты GoodCheck, иконки, `README.md`, `requirements.txt`.

Не в git (см. `.gitignore`): сборка `build/` и `dist/` с готовым exe, бинарники WireSock, zapret/winws2 и GoodCheck в `assets/`, локальные распаковки `wiresock/` и `zapret/`, runtime-данные `zapret-data/` и `KizilBypass-data/`, `settings.json`, логи, кэш Python. Для запуска из исходников нужны локальные копии бинарников в `assets/` или готовый exe из сборки.

## Сторонние компоненты и авторство

KizilBypass — оболочка и менеджеры вокруг чужих программ. Ниже указано, кто автор каждого компонента и на каких условиях он распространяется. Полные тексты лицензий лежат в `assets/zapret/LICENSE.txt` и `assets/wiresock/license/wiresock_eula.rtf`.

### zapret и WinDivert

- **zapret (ядро)** — автор **bol-van**, репозиторий https://github.com/bol-van/zapret . В бандл входит версия zapret **2.0.0** (файл `.service/version.txt`).
- **zapret-discord-youtube (Flowseal)** — сборка и обвязка стратегий вокруг zapret версии 2. Она поставляет стратегии `general*.bat`, списки, службу и скрипты. Репозиторий: https://github.com/Flowseal/zapret-discord-youtube . Copyright: Flowseal, 2024-2026.
- Лицензия zapret и сборки Flowseal: **MIT**. Текст: `assets/zapret/LICENSE.txt` (Copyright bol-van 2016-2026, Flowseal 2024-2026).
- **WinDivert** — автор **Basil Zakharov (basil00)**, https://github.com/basil00/WinDivert . Драйвер и библиотека, через которые winws2 перехватывает трафик. Лицензия на выбор: **LGPLv3 или GPLv2**. В проект включены готовые бинарники WinDivert без изменений.

### WireSock Secure Connect

- **WireSock Secure Connect** — коммерческий продукт компании **WireSock** (сайт wiresock.com): службы Windows (`WireSockAppService`, `WireSockConnectService`), CLI `wiresock-connect-cli.exe`, адаптер и драйверы. Именно WireSock поднимает туннель и применяет DPI-маски к трафику.
- Условия использования: проприетарная EULA производителя, файл `assets/wiresock/license/wiresock_eula.rtf` в этом репозитории. Исходного кода WireSock у проекта нет; KizilBypass только вызывает его CLI и службы.

### GoodCheck и входящие в него программы

GoodCheck в бандле поставляет исполняемые файлы и стратегии для перебора. KizilBypass запускает их как внешние процессы и читает результат.

- **ByeDPI / ciadpi** — программа `ciadpi.exe`, стратегия `[Rudimentary]`. Используется как один из движков GoodCheck.
- **GoodbyeDPI** — программа `goodbyedpi.exe` и набор стратегий GoodbyeDPI в `assets/goodcheck/Strategies/GoodbyeDPI/`.
- **zapret1 / winws** — старая ветка zapret (`winws.exe`) в `assets/goodcheck/Zapret1/`, используется движком GoodCheck на winws.
- **curl** — `curl.exe` и `libcurl` в `assets/goodcheck/Curl/`, нужны GoodCheck для замеров.
- У каждой из этих программ своя лицензия производителя. KizilBypass не меняет их бинарники и не выдаёт их за свой код.

### Cloudflare WARP

- Генератор в `kizilbypass/warp.py` регистрирует устройство через публичный API **Cloudflare WARP** (эндпоинты `api.cloudflare.com/client/v4/accounts/{id}/devices`) и собирает `.conf` для WireSock: приватный ключ генерируется локально (`cryptography`, X25519), в сеть уходит только запрос на регистрацию.
- Сам сервис WARP принадлежит Cloudflare и работает по условиям Cloudflare. Сгенерированные конфиги являются конфигурацией для WireSock, а не частью этого репозитория.

### Библиотеки, на которых собран проект

- **PySide6 / Qt** — основной GUI. Лицензии LGPL/GPL/коммерческая на выбор, см. документацию Qt.
- **cryptography** — генерация ключей X25519 для WARP.
- **PyInstaller** — сборка exe (инструмент сборки, в рантайм не входит).

### Собственный код KizilBypass

Интерфейс (Qt и Tk), менеджеры zapret и WireSock, генератор WARP, объединённый запуск, probe, bootstrap и диагностика написаны для этого проекта и лежат в `kizilbypass/`. Этот код управляет перечисленными программами как внешними процессами и службами; сами программы остаются собственностью их авторов на условиях выше.

## Оговорки

- Для службы zapret, запуска `winws2` и операций со службами WireSock нужны права администратора. Без них приложение честно покажет статус и предложит кнопку «Режим админа», но перечисленные операции не заработают.
- Zapret (`winws2`, WinDivert) и WireSock конфликтуют на уровне драйверов. При ручном подключении WireSock запущенный Zapret останавливается, иначе connect может молча висеть.
- Все сетевые проверки выполняются только по явному нажатию кнопок.
