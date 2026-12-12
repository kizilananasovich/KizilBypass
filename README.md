# KizilBypass

Объединение **zapret (Flowseal)**, **GoodCheck** и **WireSock + WARP** в одном приложении (Python + PySide6).

- Простой режим: большой росток-тумблер (семечко → росток → ананас), кнопка «Проверить способы» (quick/full), сохранение лучшего способа.
- Ручной режим: вкладки Zapret, GoodCheck, WireSock + WARP, Zapret + WireSock, Диагностика + лог.
- HTАPP-статус в шапке, кнопка «Режим админа» (перезапуск с правами администратора через UAC).
- Portable-данные рядом с exe (`KizilBypass-data/`).

Версия: см. `kizilbypass/__init__.py`.

## Сборка

Требуется Python 3.10 с PySide6 и PyInstaller:

```powershell
py -m pip install PySide6 PyInstaller cryptography
py -m PyInstaller KizilBypass.spec --noconfirm
# результат: dist\KizilBypass.exe (~76 МБ)
```

Точка входа: `main.py` → `kizilbypass.qtgui.main` (PySide6).
Старый Tkinter GUI: `kizilbypass/gui.py` (`KIZILBYPASS_GUI=tk`).

## Данные и биначники

В репозитории только исходный код + текстовые стратегии/списки zapret (`assets/zapret/*.bat`, `lists/*.txt`) и иконки.
Бинарники WireSock, zapret/winws2 и GoodCheck (`assets/wiresock/`, `assets/goodcheck/`, `assets/zapret/bin/`),
а также `build/`, `dist/`, `zapret-data/`, `settings.json` и логи — в `.gitignore` и в git не попадают.
Для запуска из исходников нужны локальные копии в `assets/` (см. `kizilbypass/paths.py`) либо готовый
`KizilBypass.exe` из релиза/сборки.

## Лицензия на сторонние компоненты

zapret/Flowseal, WireSock Secure Connect и GoodCheck — их собственные лицензии, см. `assets/zapret/LICENSE.txt`
и документацию соответствующих проектов.
