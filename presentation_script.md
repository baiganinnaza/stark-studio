# Stark — KIMEP AI Challenge 2026: текст выступления

Выступает: Dinmukhamed Iliyassuly, NIS Almaty-Nauryzbai
Направление: AI in Robotics and Automation
Длительность: ~7.5 минут вместе с демо (лимит 8 минут)

Речь — на английском (по правилам конкурса). Блоки «Глубже» — на русском: что стоит за слайдом и как отвечать на вопросы жюри.

---

## Слайд 1. Cover (~20 с)

**Speech:**

> Good afternoon. I’m Dinmukhamed Iliyassuly from NIS Almaty-Nauryzbai. This is **Stark**. Our track is AI in Robotics and Automation. In one sentence: Stark takes the 3D CAD model that engineers already have, and in about one second it plans how a worker should assemble the product, step by step, for AR glasses.

**Глубже:** CAD — 3D-модель изделия, которую конструктор рисует в SolidWorks, КОМПАС и т. п. STEP — универсальный формат обмена, его экспортирует любая CAD-программа. Поэтому Stark не зависит от того, в чём работает завод.

---

## Слайд 2. Problem (~45 с)

**Speech:**

> Assembly is expensive: about 40 percent of manufacturing cost. Today workers assemble from paper or PDF drawings, which leads to missing parts, wrong orientation and rework. We know AR instructions help. At Boeing, AR cut wire-harness assembly time by 25 percent and significantly reduced errors. A Boeing and Iowa State study showed about 90 percent better first-time quality. So why doesn’t every factory use AR? Because every AR instruction is still created by hand, by specialists in 3D modelling and programming. That is the bottleneck we remove.

**Глубже:** Главная мысль: эффект AR уже доказан, проблема в стоимости создания контента. Мы не изобретаем AR, мы автоматизируем самую дорогую часть.

- «First-time quality» — доля операций, сделанных правильно с первого раза.
- Источники: цифра Boeing — цитата инженера Boeing Research & Technology в статье CIO, июль 2016 (проверено). Цифры Clemson (~40%) и Iowa State (~90% / ~30%) **проверить до выступления**.

---

## Слайд 3. Solution (~40 с)

**Speech:**

> Stark has two parts. **Stark Studio** runs on the engineer’s computer. The engineer uploads a STEP file. Our AI plans the assembly order and the insertion path of every part. The engineer reviews and edits the steps in a 3D editor, then exports one **.stark** package. **Stark Player** will show it on XREAL AR glasses, with each part flying into place on the workbench. Studio works today; the Player is our next milestone. The key change: the engineer doesn’t write instructions any more. They only review what the AI proposes.

**Глубже:** `.stark` — обычный zip-архив:

- `model.glb` — 3D-модель, каждая деталь отдельный узел;
- `steps.json` — шаги и пути установки;
- `hints/*.json` — подсказки на трёх языках;
- `manifest.json` — описание пакета.

Формат описан в спецификации — это контракт между Studio и Player. Плеер можно писать отдельно, про CAD ему знать ничего не нужно.

---

## Слайд 4. AI method 1: Assembly by disassembly (~50 с)

**Speech:**

> This is the core AI method: automated planning. Searching directly for how to build a product is a huge search space. But checking whether one part can come out is easy: can it slide out in a straight line without hitting anything? So our planner loops. It finds every part that can come out, picks the best one by our rules, removes it, and repeats until nothing is left. Then we reverse the order: that’s the assembly sequence. And we reverse each direction: that’s the animation of the part flying in. Collisions are checked with the FCL library on real triangle meshes, with 0.15 millimetre tolerance and a fast bounding-box filter first. That’s why it runs in under a second.

**Глубже (как это устроено в коде, `planner.py`):**

1. **Направления.** Для каждой детали по очереди пробуются: ось симметрии крепежа (болт выходит вдоль своей оси), затем ±X, ±Y, +Z, собственные оси детали, и **вниз сквозь стол в последнюю очередь** (только для крепежа, например гаек снизу).
2. **Проверка столкновения.** Деталь мысленно сдвигается по направлению мелкими шагами (0.5–10 мм в зависимости от толщины). На каждом шаге сначала дешёвая проверка «пересекаются ли коробки вокруг деталей», и только если да — точная проверка пересечения треугольников в FCL.
3. **Допуск 0.15 мм.** Сетки слегка «ужимаются» внутрь, чтобы касание поверхностей не считалось столкновением: в реальных моделях детали часто касаются вплотную.
4. **Почему это ИИ.** Это классическое ИИ-планирование: поиск в пространстве состояний с эвристиками (тот же класс задач, что планирование действий робота). Не нейросеть, и это осознанный выбор: результат объяснимый и одинаковый при каждом запуске.

---

## Слайд 5. Heuristics (~45 с)

**Speech:**

> When several parts are free, which one goes first? We designed a ranked set of rules. One: fasteners first, and nuts before bolts, because CAD doesn’t model threads. Two: nothing may float. After removing a part, the rest must stay connected; we check that on a contact graph of which parts touch. Three: housings come out after the parts inside them, so in assembly the housing goes in first. Four: top and small parts first. Real CAD is messy, so the planner also detects fasteners by name and by shape, merges identical parts into one step, attaches bolts to the part they hold, and flags anything suspicious for the engineer instead of guessing.

**Глубже:**

- **Граф касаний.** Для каждой пары деталей считается расстояние между сетками; меньше ~0.8 мм — детали соединены ребром графа. Правило «ничего не висит»: после снятия детали оставшиеся (без крепежа) должны остаться одной связной группой.
- **Крепёж по имени:** регулярное выражение («болт», «гайка», bolt, nut, DIN 912, ISO 4762, M6 и т. п.). **По форме:** маленькая (<12% размера сборки) и вытянутая (длина ≥ 2 диаметров) деталь. Валы и тяги исключены, чтобы их не приняли за болты.
- **Пометка «review»:** детали пересекаются уже в исходной модели (запрессовка, ошибка конструктора) или деталь не выходит ни по одному прямому направлению. Алгоритм не угадывает, а отдаёт решение человеку.

---

## Слайд 6. AI method 2: Language model (~35 с)

**Speech:**

> The second AI component is a large language model. For every step it writes one short instruction for the worker, at most 80 characters, in Kazakh, Russian or English, because in glasses you read at a glance. Privacy is designed in: the model only receives text, meaning part names, fasteners, tool and torque. The CAD file and the geometry never leave the computer, and the server listens only on localhost. That’s essential for factories under NDA. With no internet, built-in templates write the hints, so Stark never depends on the cloud.

**Глубже:** Модель — Claude, через Anthropic или OpenRouter (по тому, какой ключ задан). Модели отправляется JSON со списком шагов и инструкция: «одно предложение, повелительное наклонение, ≤ 80 символов, не выдумывай инструмент и размеры». Если ответа нет — сразу работают шаблоны вида «Установите: X; закрепите Y ×4». Пример подсказки на слайде иллюстративный, не реальный вывод программы.

---

## Слайд 7. Stack (~30 с)

**Speech:**

> We build on proven open-source engines and focus our own work on the planning logic. OpenCascade reads industrial STEP files. FCL and trimesh do exact collision checks. The planner is our own Python code. The editor is a FastAPI server with a three.js 3D view. The model is exported as glTF, simplified to 200 thousand triangles so glasses can render it smoothly. All core libraries are open source: no licence fees and no vendor lock-in.

**Глубже:**

- **Упрощение модели.** Если сборка больше 200 тыс. треугольников, сетки децимируются, крепёж — в 4 раза сильнее: мелкие болты на очках не нужны в высокой детализации.
- **Одинаковые детали** (все болты M6) хранятся как одна сетка + несколько положений: экономия памяти и размера файла.
- **Две системы координат.** Внутри — миллиметры, ось Z вверх; в glTF — метры, ось Y вверх. Перевод: (x, y, z) → (x, z, −y) и ×0.001.

---

## Слайд 8. Results (~40 с)

**Speech:**

> Results. On our 17-part test gearbox, the whole pipeline takes about 0.6 seconds and produces 8 steps in a physically valid order: base, housing, bearing, shaft, gear, brackets with four M4 bolts, cover with four M6 bolts, and the handwheel. On the AS1 reference assembly, 18 parts become 4 steps that match the manual sequence. On an open NEMA17 planetary gearbox, 20 parts become 15 steps, and 3 steps are correctly flagged, because the CAD model itself has intersecting parts. All 10 end-to-end tests pass.

**Глубже:**

- **Тесты сквозные:** каждый строит тестовую сборку, прогоняет весь настоящий конвейер и проверяет физику порядка (основание первым, подшипник раньше вала, вал раньше шестерни, крышка после корпуса, болты M4 ставятся сбоку, а не сверху).
- AS1 — эталонная сборка OpenCascade / CAx-IF. NEMA17 — открытый редуктор (лицензия MIT).

---

## Слайд 9. Live demo (~90 с)

**Speech + действия:**

> Let me show it live.

1. Нажать «Тестовая сборка». *“The gearbox loads, and the plan appears in under a second.”*
2. Показать список шагов. *“Eight steps. Notice the bolts are attached to the cover and the brackets they hold.”*
3. Нажать ▶ Проиграть и потянуть ползунок «Разлёт». *“Each part flies into place along the direction the planner found.”*
4. Перетащить шаг или изменить подсказку, затем «Экспорт .stark». *“The engineer stays in control, and this file is what the glasses will load.”*

**Глубже:** Перед выступлением запустить `stark-studio serve` и открыть http://127.0.0.1:8040. Если что-то упадёт — вернуться на слайд 8 со скриншотом. Интернет для демо не нужен.

---

## Слайд 10. Traction and next steps (~40 с)

**Speech:**

> We are Demo Day finalists of the FIZMAT Deeptech Accelerator, in the top 20 of 50 teams, and we are in discussions with Alageum Electric and Qarmet. Next: the Stark Player on XREAL glasses, sub-assemblies, physics-based stability, and a first factory pilot. Our honest limits today: parts move only in straight lines, rotations and press fits are flagged for the engineer, and we’ve tested assemblies of up to 20 parts. As the rules require, we used Claude Code to help write and edit the code; the planning approach and its rules are our own design.

**Глубже — если спросят «а на реальных заводских моделях?».** Замер на копиях тестового редуктора (ноутбук, AMD Ryzen 5 5600H):

| Деталей | 17 | 68 | 136 | 272 | 544 |
|---|---|---|---|---|---|
| Время, с | 0.3 | 2.0 | 6.5 | 22 | 91 |

Время растёт примерно квадратично: вдвое больше деталей — примерно вчетверо дольше. 500 деталей — около полутора минут, всё ещё быстрее дней ручной работы. Замер **оптимистичный**: одинаковые модули группируются в общие шаги, а в реальном CAD детали чаще уникальные и сетки сложнее. Как ускорить: после снятия детали перепроверять только её соседей, а не всю сборку, и добавить пространственный индекс.

---

## Слайд 11. KIMEP + Thank you (~25 с, только если остаётся время)

**Speech:**

> At KIMEP we’d like to take Stark further in three ways: research on learning-based planning using open CAD datasets, pilots with Kazakhstan manufacturers through KIMEP’s industry partners, and market validation with the business school. Thank you. I’m happy to take your questions.

---

## Если не укладываетесь в 8 минут

Сначала сократить слайд 11, затем слайд 7.

## Источники

- Al Sacco, “Google Glass takes flight at Boeing”, CIO, 13 Jul 2016 — https://www.cio.com/article/3095132/google-glass-takes-flight-at-boeing.html (проверено)
- Iowa State University news, 11 May 2015 — https://www.news.iastate.edu/news/2015/05/11/augmentedreality (проверить)
- Clemson University, ASME IDETC 2011, DETC2011-47530 — https://cecas.clemson.edu/cedar/wp-content/uploads/2017/03/DETC2011-47530.pdf (проверить)
