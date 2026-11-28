# Stark Player

* [`rokid/`](rokid/) — **Stark для Rokid Glasses**: нативное Android-приложение, пакеты приходят
  из Studio по USB-кабелю. Сборка: `rokid/build.sh`.
* XREAL (ниже) — план.

# Stark Player (Unity, XREAL Air 2 Ultra + Beam Pro)

Здесь будет Unity-проект плеера (Unity 6000.0 LTS, URP, XREAL SDK 3.1).
Вход: пакет `.stark`, формат описан в [`spec/stark-format-v1.md`](../spec/stark-format-v1.md).
Тестовый пакет для разработки: `samples/gearbox_module.stark`.

Архитектура модулей (Core / Presentation / Device / Adapters) в документе
`design/stark-software-architecture-xreal.md` в файлах проекта.
