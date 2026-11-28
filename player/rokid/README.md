# Stark для Rokid Glasses

Плеер пакетов `.stark` для очков **Rokid Glasses** (RG-glasses, YodaOS-Sprite на Android 12,
дисплей 640×480, 240 dpi). Нативное приложение на Java без зависимостей: разбор пакета и GLB,
3D-схема шага на OpenGL ES 2.0, подсказки ru/kk/en, управление тачпадом на дужке.
Пакет `app.stark.rokid`, тот же, что у прежней сборки 0.1.3. Сеть, камера и QR-коды не нужны:
модель приходит **по USB-кабелю** из Stark Studio.

## Как это работает

```
Stark Studio (ПК, 127.0.0.1)            кабель USB-C (adb)            Rokid Glasses
  «На очки» / glasses send  ──► inbox/<проект>.stark  (push .part → mv)
                            ──► inbox/current.json  {file, sha256}     ──► Stark раз в 0,8 с
                                                                            видит сигнал, сверяет
  ждёт ответ (≤ 12 с)       ◄── files/status.json   {loadedSha|error} ◄── sha256, открывает пакет
```

Папка на очках: `/sdcard/Android/data/app.stark.rokid/files/`. Прошивка Rokid через adb
разрешает только файловые операции (`am`, `pm`, `dumpsys`, `input`, `adb install` запрещены),
поэтому протокол файловый. Чтобы вывести Stark на передний план, Studio вызывает `monkey`.
Если Stark закрыт, пакет подхватится при следующем запуске.

Официальный SDK Rokid (CXR-S, `com.rokid.cxr:cxr-service-bridge:1.10.2` из
`https://maven.rokid.com/repository/maven-public/`) связывает очки с **телефоном** по Bluetooth.
Для передачи с ПК по кабелю он не нужен, поэтому в приложение не подключён.

## Установка на очки (один раз)

Прошивка отвечает на `adb install` ошибкой `not allow package install!`, поэтому APK ставится
официальным путём Rokid **через телефон**:

1. Соберите APK: `player/rokid/build.sh` → `player/rokid/dist/stark-rokid-0.2.1.apk`.
2. Передайте APK на очки через приложение Rokid на телефоне (Hi Rokid, CXR-M) и подтвердите
   установку на самих очках. Прежняя сборка 0.1.3 подписана другим ключом: если она стоит,
   сначала удалите её.
3. Откройте Stark на очках один раз, чтобы он создал свою папку.

Дальше приложение остаётся на очках, а пакеты идут по кабелю. На устройствах, где adb-установка
разрешена (Rokid Station, телефоны), подойдёт `stark-studio glasses install`.

## Отправка модели

Очки подключены кабелем, в настройках разработчика включена отладка по USB, на очках
подтверждён запрос «Разрешить отладку». Затем:

* в редакторе Studio кнопка **«На очки»**;
* или `stark-studio glasses send <id проекта | файл.stark>`;
* `stark-studio glasses devices` покажет очки и версию Stark на них.

## Управление на очках

| Тачпад | Действие |
|---|---|
| свайп вперёд / назад | следующий / предыдущий шаг (в меню можно поменять направление) |
| касание | пункты самопроверки шага, повтор анимации; на экране «Сборка завершена» — начать сначала |
| долгое или двойное касание | меню: продолжить, сначала, язык подсказок, направление и чувствительность свайпа, 3D вкл/выкл, образец |
| «назад» дважды | выход |

Один свайп = один шаг: события тачпада в течение 0,5 с (в меню можно 1 с) считаются тем же свайпом.
Работают и DPAD/Enter (клавиатура, эмулятор), и касания экрана (телефон, Rokid Station).
Прогресс (текущий шаг) хранится для каждого пакета отдельно. Встроенный «Образец» — сборка
`samples/gearbox_module.stark`.

## Сборка

Нужны Android SDK (`~/Android/Sdk` или `ANDROID_HOME`) и JDK 17+. Скрипт сам берёт JDK
из Android Studio (`jbr`).

```bash
player/rokid/build.sh        # JVM-тесты ядра + release-APK (подписан отладочным ключом)
```

Проект открывается в Android Studio как обычный Gradle-проект (Gradle 9.2.1, AGP 9.0.1).

```
app/src/main/java/app/stark/rokid/
  core/StarkPackage.java   пакет .stark v1 и проверки контракта (spec/stark-format-v1.md)
  core/GlbModel.java       GLB: узлы-детали, сетки → плоские треугольники с нормалями
  core/StepText.java       тексты HUD;  core/TouchGesture.java  жесты касанием
  PackageStore.java        inbox, сигнал current.json, ответ status.json, настройки
  ModelRenderer.java       3D на GLES 2.0: готовые тусклые, шаг голубой, крепёж оранжевый
  MainActivity.java        экраны, меню, клавиши тачпада Rokid (SPRITE_SWIPE_*, DPAD, ENTER, BACK)
```
