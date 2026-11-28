# Stark: финал KIMEP AI Challenge, 28 ноября 2026, 14:00

Строго 5 минут, полностью на английском, в центре — как работает ИИ. Цель по времени: **4:40** (20 с запаса).
Речь на английском. Строки «На слайде» и блоки «Глубже» на русском: что показать и что ответить жюри.

| # | Слайд | Время | К концу слайда |
|---|---|---|---|
| 1 | Title | 0:15 | 0:15 |
| 2 | Problem | 0:25 | 0:40 |
| 3 | Hybrid AI | 0:15 | 0:55 |
| 4 | Assembly by disassembly | 0:45 | 1:40 |
| 5 | Heuristic evaluation | 0:25 | 2:05 |
| 6 | When it gets stuck | 0:35 | 2:40 |
| 7 | Why not deep learning | 0:15 | 2:55 |
| 8 | Language model | 0:15 | 3:10 |
| 9 | Live demo | 0:50 | 4:00 |
| 10 | Results | 0:25 | 4:25 |
| 11 | Next + KIMEP | 0:15 | 4:40 |

**Если не укладываетесь:** сначала убрать вторую фразу слайда 7, потом последнюю фразу слайда 5, потом сократить демо до Studio без очков.

---

## 1. Title (0:15)

**На слайде:** STARK · AI that writes assembly instructions from CAD · имя, школа · трек IoT & Robotics.

> Good afternoon. I'm Dinmukhamed Iliyassuly from NIS Almaty-Nauryzbai. This is Stark. Stark isn't the glasses. It's the AI that writes what the glasses show.

**Глубже:** в списке финалистов проект называется «Stark Smart Glasses», и жюри ждёт очки. Первая фраза снимает вопрос «где очки?»: очки будут в демо.

---

## 2. Problem (0:25)

**На слайде:** одна цифра крупно: **−25%** времени сборки с AR (Boeing) · ниже: «Every AR instruction is still made by hand».

> AR instructions work. At Boeing, AR cut wire-harness assembly time by 25 percent. But every AR instruction is still built by hand, by 3D specialists. Stark takes the CAD model a factory already has and plans the whole assembly automatically. The engineer only reviews.

**Глубже:** источник — CIO, 13.07.2016, цитата инженера Boeing (проверено). Цифру Iowa State «90%» **не использовать**: она есть только во вторичных пересказах, а в новости самого Iowa State сказано лишь «значительно меньше ошибок и быстрее».

---

## 3. Hybrid AI (0:15)

**На слайде:** STEP → [Planning AI: geometry] → [Language model: words] → .stark → glasses.

> Stark is hybrid AI. A planning AI reasons about geometry. A language model writes the words. Each does what it does best.

---

## 4. Assembly by disassembly (0:45)

**На слайде:** цикл из трёх стрелок **Perceive → Reason → Act**, под ним «reverse = assembly order + insertion path». Мелко: *Homem de Mello & Sanderson, IEEE T-RA 1990/1991 (CMU)*.

> The core is a planning agent, based on assembly-by-disassembly, an approach from Carnegie Mellon research. Planning an assembly directly is a huge search. But checking whether one part can come out is easy. So our agent loops. It perceives, with exact collision checks on the real triangle meshes. It reasons, with a heuristic evaluation function. And it acts, by removing the best part. Reversed, that's the assembly and the animation. To make it fast, cheap bounding boxes filter first, and exact mesh checks run only where boxes overlap: 300 times fewer checks on a real robot gripper.

**Глубже:**
- **Homem de Mello & Sanderson** (Carnegie Mellon): «AND/OR graph representation of assembly plans», IEEE Transactions on Robotics and Automation 6(2), 1990, и «A correct and complete algorithm for the generation of mechanical assembly sequences», там же, 7(2), 1991. Их идея: задача построения порядка сборки превращается в задачу разборки, где каждая операция разборки обратна допустимой операции сборки.
- **Чем мы отличаемся:** они перечисляют *все* последовательности (AND/OR-граф). Это полно, но число вариантов растёт взрывообразно. Мы идём по одному пути, жадно, с эвристикой, поэтому 17 деталей считаются за 0.3 с.
- **Восприятие:** библиотека FCL проверяет пересечение треугольников; детали сдвигаются мелкими шагами; сначала дешёвая проверка габаритных коробок. Сетки ужаты на 0.15 мм, чтобы касание не считалось столкновением.
- **Направления:** ось симметрии крепежа, затем ±X, ±Y, +Z, собственные оси детали; вниз сквозь стол — последним и только для крепежа.

---

## 5. Heuristic evaluation (0:25)

**На слайде:** 4 строки-правила с иконками.

> The heuristic encodes assembly knowledge. When taking apart: fasteners first, nuts before bolts. Prefer moves where nothing is left floating. Housings come out after their contents. Anything doubtful is flagged for the engineer, never guessed.

**Глубже:**
- **«Ничего не висит»:** граф касаний (детали ближе ~0.8 мм соединены ребром); после снятия детали остальные, без крепежа, должны остаться одной связной группой. Это приоритет, а не запрет.
- **Гайки раньше болтов:** резьба в CAD не моделируется, болт «вынимается» и с гайкой, поэтому порядок задаёт правило.
- **Крепёж** распознаётся по имени (болт, гайка, DIN, ISO, M6…) и по форме (маленькая и вытянутая деталь).

---

## 6. When it gets stuck (0:35)

**На слайде:** маленький граф «кто кого блокирует» для направления ↑ с выделенной группой. Мелко: *Wilson & Latombe, Artificial Intelligence 72, 1994*.

> Real CAD is harder. Sometimes no single part can come out. Then we use directional blocking graphs, from Wilson and Latombe, published in the Artificial Intelligence journal. For each direction: which part blocks which. The smallest group that nothing outside is holding comes out together, as a sub-assembly. And purchased parts, like a servo motor, are tried as one unit. We keep that only if the plan gets better.

**Глубже:**
- **Wilson & Latombe**, «Geometric reasoning about mechanical assembly», *Artificial Intelligence* 72(1–2):371–396, 1994 (Stanford). Ключевое понятие — **non-directional blocking graph**: качественное представление внутренней структуры сборки (кто кому мешает и в каком направлении), которое эффективно вычисляется из геометрической модели.
- **Наша версия упрощённая, говорите это честно:** граф строим только для наших направлений (оси и собственные оси детали), а не для всей сферы направлений. Только для переносов, только когда по одной деталь не выходит. Группа = деталь плюс всё, до чего из неё можно дойти по рёбрам «мешает», не больше половины оставшихся деталей.
- **Подсборки из CAD** (сервопривод из 8 тел) пробуются как одно целое по принципу «генерируй и проверяй»: план перестраивается, и объединение остаётся, только если пометок «проверить» стало меньше. Поэтому на AS1, где подсборки в CAD не совпадают с настоящими узлами, ничего не ломается.

---

## 7. Why not deep learning (0:15)

**На слайде:** слева три слова: **No data · Must be physically valid · Explainable**. Справа столбики: доля правильно поставленных деталей, 10–15 деталей: GPT-5 **21%**, Gemini 2.5 Pro **24%** (CADMate, ACL 2026).

> Why not a neural network? There's no data: factories can't share CAD. And general models fail at this: at ACL 2026, GPT-5 placed only 21 percent of parts correctly in assemblies of 10 to 15 parts. Ours checks every move against real geometry, the same principle as MIT's ASAP planner.

**Глубже:** ASAP: Tian et al., ICRA 2024 (MIT), arXiv 2309.16909. Сборка через разборку, поиск по дереву, проверка столкновений и устойчивости в физической симуляции. Поиск направляют геометрические эвристики **или графовая нейросеть, обученная на симуляции**. Это и есть наш следующий шаг.

---

## 8. Language model (0:15)

**На слайде:** «Install the cover and fasten 4 × M6 bolts» · ru / kk / en · «names only, never geometry».

> The language model gets only part names, never geometry, and writes one short instruction per step, in Kazakh, Russian or English.

**Глубже:** Claude через Anthropic или OpenRouter. Не длиннее 80 символов, повелительное наклонение, «не выдумывай инструмент и размеры». Без интернета работают шаблоны. Сервер слушает только этот компьютер (NDA).

---

## 9. Live demo (0:50)

**Действия** (Studio уже запущена, вкладка открыта, интернет не нужен):
1. «Тестовая сборка» → *"Seventeen parts, planned in under a second."*
2. ▶ Проиграть → *"Each part flies in along the path the planner found."*
3. Показать шаг с болтами → *"Bolts are attached to the part they hold."*
4. Очки Rokid: свайп вперёд → *"And this is the same package in our prototype player on Rokid glasses. Swipe: next step."*

**Глубже:** в плеере зашит тот же `gearbox_module.stark` (байт в байт). Подсказки там только на русском, поэтому их не зачитывайте. Привязки к столу нет, поэтому не говорите «on the workbench». Если что-то падает, переходите на слайд 10 со скриншотом.

---

## 10. Results (0:25)

**На слайде:** три строки: Gearbox 17 parts · 8 steps · 0.3 s | AS1 18 parts · matches manual | Robot gripper (SolidWorks) 34 parts · 18 → 11 steps · forced moves 2 → 0.

> Results. Our gearbox: a physically correct order. The AS1 reference assembly: matches the manual sequence. A real 34-part robot gripper from SolidWorks: sub-assembly reasoning took it from 18 steps to 11, and from two forced moves to zero. The remaining flags are real: meshing gears and press-fit bearings.

**Глубже:** захват — Robonine Follower Gripper для руки SO-ARM101, открытое железо (CERN-OHL-P). План — 5.4 с. Из 5 оставшихся пометок 4 — пересечения, которые есть в самой модели (зацепление шестерни с рейкой, подшипники в посадке, саморезы в корпусе сервопривода), и 1 — «узел: собрать заранее». Чего нет: порядок внутри найденного узла пока не планируется, подшипники идут раньше рамы.

---

## 11. Next + KIMEP (0:15)

**На слайде:** Learn from engineer corrections · Pilots: Alageum Electric, Qarmet · Same plan → robot arms. Внизу мелко: раскрытие использования ИИ (см. ниже).

> Next: learning the heuristic from every engineer correction, pilots with Alageum Electric and Qarmet, and the same plan for robot arms. At KIMEP we want to build that learning loop with SCSAI. Thank you.

**Раскрытие использования ИИ** (мелко на последнем слайде, этого требуют правила). Формулировка должна быть точной: блокирующие графы и иерархическое планирование вчера реализованы с помощью Claude Code.
> *AI tools: we used Claude Code as a coding assistant to write and test code, including implementing published methods (blocking graphs). Problem framing, design decisions and evaluation are ours.*

---

## Вопросы жюри

**"Is the planner really AI?"**
> Yes, classical AI: search, planning and geometric reasoning. The method we use when it gets stuck was published in the *Artificial Intelligence* journal. It doesn't learn yet, and that's deliberate.

**"Why heuristics and not a full search?"**
> Even deciding whether an assembly can be split into two parts is NP-complete in general: Kavraki, Latombe and Wilson proved it in 1993. Full enumeration, like the AND/OR graphs, explodes. We need an answer in a second, so we search greedily with a heuristic, and the engineer reviews.

(Kavraki, Latombe, Wilson, «On the complexity of assembly partitioning», Information Processing Letters 48(5), 1993: доказано для плоских сборок из многоугольников.)

**"Greedy: what if it picks wrong and gets stuck?"**
> Removing a part never blocks another one, so the set of removable parts only grows. If a straight-line disassembly exists, greedy finds it. The heuristic only affects the quality of the order. And when nothing can come out alone, the blocking graph finds a group.

**"Where's the learning?"**
> Next step: every edit an engineer makes is a labeled example of a better order. ASAP from MIT guides the same kind of search with a graph neural network trained in simulation. We want to learn from real engineer corrections instead.

**"What exactly is yours, and what comes from papers?"**
> The principles come from research: assembly by disassembly and blocking graphs. Ours: the whole pipeline from STEP to glasses, the heuristic rules, handling messy real CAD (names, fasteners, interferences), the editor, the .stark format and the player.

**"How is it so fast?"**
> Three levels. First, a box swept along the move filters out parts that aren't in the way. Second, at every step a cheap box test runs before the exact one. Third, the exact check uses a bounding-volume hierarchy in the FCL library. On the 34-part gripper that's 300 times fewer exact checks: about nineteen thousand instead of five and a half million.

Что именно ускоряет планировщик (замер на захвате 34 детали / редукторе 17 деталей):

| # | Метод | Что делает | Эффект |
|---|---|---|---|
| 1 | Коробка заметания (swept AABB) | коробка, которую деталь «заметает» при движении; детали вне неё не проверяются вообще | 5.6 млн → 1.7 млн проверок (×3.3) |
| 2 | Проверка коробок на каждом шаге | перед точной проверкой — 6 сравнений чисел: пересекаются ли коробки | 1.7 млн → 18 778 (×90) |
| 3 | BVH в FCL | точная проверка спускается только в ветки дерева коробок, где они пересекаются | одна точная проверка ≈ 0.1–0.3 мс |
| 4 | Дистанция выхода | деталь двигается, только пока её коробка не отойдёт от остальных, а не «в бесконечность» | меньше шагов |
| 5 | Адаптивный шаг | шаг = ⅓ толщины самой тонкой детали, 0.5–10 мм, не больше 600 шагов | мелкий шаг только там, где нужно |
| 6 | Порядок направлений | крепёж сначала вдоль своей оси, «вниз» последним; на первом свободном направлении — стоп | меньше попыток |
| 7 | Один раз заранее | ужатые сетки, пары интерференций, граф касаний | не пересчитываются в цикле |
| 8 | Одинаковые детали | одна сетка на все болты M6, вынимаются одним шагом | меньше итераций |
| 9 | Дорогое — только когда нужно | граф блокировки — только когда застрял, с кэшем; пробы подсборок — только если есть пометки | редуктор и AS1 за это не платят |

Итого: в 300 раз меньше точных проверок на захвате, в 51 раз на редукторе. Наивный способ на захвате занял бы по грубой оценке минуты (5.6 млн × ~0.14 мс ≈ 13 мин); на сцене эту оценку не называть, только «300 times fewer».

Дальнейшее ускорение, если спросят: после снятия детали перепроверять только те, которым она мешала (монотонность: свободная деталь остаётся свободной), общий пространственный индекс по деталям и проверка кандидатов параллельно на всех ядрах процессора.

**"Does it scale?"** Копии редуктора на ноутбуке:

| Деталей | 17 | 68 | 136 | 272 | 544 |
|---|---|---|---|---|---|
| Время, с | 0.3 | 2.0 | 6.5 | 22 | 91 |

> Roughly quadratic. Five hundred parts take about a minute and a half, still far faster than days of manual work. Next: re-check only the neighbours of a removed part.

**"Why not just ask ChatGPT / Claude for the order?"** Приватность здесь не главный аргумент: у Anthropic есть коммерческие условия без обучения на данных клиента, нулевое хранение по согласованию и Claude в облаках AWS, Google и Microsoft. Главное — сама задача.
> Privacy is solvable, enterprise plans exist. The real reason is the task itself. First, size: our 34-part gripper is a 5.7-megabyte STEP file, about one and a half million tokens. That's more than the model's whole context window. Second, it's computation, not language: to plan that gripper, our planner ran almost nineteen thousand exact collision checks on triangle meshes. A language model can't guarantee that. An ACL 2026 paper, CADMate, tested GPT-5 and Gemini 2.5 Pro on CAD assembly: with 10 to 15 parts, they placed only about one part in five correctly, and the authors write that they "fail fundamentally in spatial reasoning". Even their specially trained model does the collision checks in a geometry engine. And honestly, we did use Claude: Claude Code helped us write Stark. That's the right split: AI writes the program and the words, and the program checks the geometry.

(Цифры замерены на этом ноутбуке: gripper.step 5.73 МБ, 74 826 строк, ≈1.5 млн токенов по грубой оценке ~4 символа на токен; контекст Claude Opus 5.5 — 1 млн токенов. 18 778 проверок столкновений, у редуктора 1 321. Маленький редуктор, 0.22 МБ, в контекст поместился бы, поэтому основной аргумент — проверки, а не размер.)

---

## Источники

- Homem de Mello, L. S., Sanderson, A. C. AND/OR graph representation of assembly plans. *IEEE Trans. Robotics and Automation* 6(2):188–199, 1990. DOI 10.1109/70.54734
- Homem de Mello, L. S., Sanderson, A. C. A correct and complete algorithm for the generation of mechanical assembly sequences. *IEEE Trans. Robotics and Automation* 7(2):228–240, 1991. DOI 10.1109/70.75905
- Kavraki, L., Latombe, J.-C., Wilson, R. H. On the complexity of assembly partitioning. *Information Processing Letters* 48(5):229–235, 1993.
- Wilson, R. H., Latombe, J.-C. Geometric reasoning about mechanical assembly. *Artificial Intelligence* 72(1–2):371–396, 1994.
- Tian, Y. et al. ASAP: Automated Sequence Planning for Complex Robotic Assembly with Physical Feasibility. *ICRA 2024*, arXiv:2309.16909.
- Al Sacco. Google Glass takes flight at Boeing. *CIO*, 13 Jul 2016.
