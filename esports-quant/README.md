# Esports Quant 0.3.6 — hybrid adaptive learning engine

**This package includes a derivative of the purchased Efferd template.** The original template license was not included in the supplied archive; use and redistribution remain subject to the license purchased by the user. Version 0.3.2 introduced the hybrid adaptive ensemble, retained in 0.3.3: LightGBM, River Adaptive Random Forest, Hoeffding Adaptive Tree, Gaussian Naive Bayes, adaptive expert weighting and online beta calibration. It observes multi-timescale paired CLOB snapshots and learns only from confirmed live resolutions. It remains shadow-only and does not place orders.

## Windows
- Python 3.11 or 3.12 is required; Python 3.12 is recommended.
- Extract the complete ZIP into a normal folder. Keep the `frontend\\out` directory and all files together.
- Double-click `START_WINDOWS.bat`. The default session is 20 minutes (1200 seconds), matching the planned paper-test window; change it in the duration field for longer runs. On first launch, `SETUP_PYTHON_WINDOWS.bat` creates an isolated `.venv` and installs the pinned Python dependencies, including LightGBM and River. Internet access is required for this one-time installation.
- The release ZIP already contains the compiled frontend in `frontend\\out`. Node.js and Bun are not needed to run the packaged release. They are only needed if rebuilding the UI from a full source checkout.
- Both the dashboard and `python -m esports_quant live` default to 20 minutes. Old browser settings that contain the previous 300-second default are migrated in both the native and legacy interfaces.
- `START_LEGACY_WINDOWS.bat` opens the previous dashboard using the same isolated Python environment.

## Current integration scope
The signal engine still receives public CLOB order books only. The learner now builds 116 microstructure and trajectory features from synchronized paired books: multi-level depth, queue imbalance, microprice, book slope, top-of-book order-flow imbalance, complementary-outcome divergence, logit returns, volatility, trend efficiency, drawdown and age-stratified observation-age context. It freezes up to 32 forecasts per market across eight age strata instead of retaining one early snapshot. Each market contributes total training weight 1, so long-lived markets do not dominate the learner. The always-on stack combines LightGBM (chronological rolling retraining in a background thread), River Adaptive Random Forest (per-tree drift adaptation), Hoeffding Adaptive Tree, Gaussian Naive Bayes, a market-price expert, adaptive log-loss weighting and online beta calibration. An optional 2026 TabPFN-3 foundation-model expert can be enabled on a CUDA-capable machine and is retrained from the rolling market history. It persists River state, LightGBM model, training history and unresolved snapshots separately under `runs/learning_*`. Only confirmed live resolutions train it; demo and replay are excluded. It reports prequential Brier/log-loss against the market baseline and keeps a shadow-only decision policy. **There is still no live match telemetry** (rounds, score, kills, economy, player state, map state or team-form feed). The model currently learns market microstructure, not the underlying game state. Momentum, Reversal, Imbalance and FDM remain separate heuristic indices.
Original Efferd Next.js/shadcn/Radix/Recharts app shell, area, pie, stacked bars and line charts are used directly, with actual /api/state data. The overview includes the original chart tooltips, delta indicators, gradients and component animations. Light/dark preserve original tokens; color uses a custom violet/teal/pink/amber palette. The event results dialog is implemented with Radix, shows the last 200 confirmed market results. No sample support dashboard figures are rendered. Secondary pages (launch, event controls, settings, reports) currently embed the complete legacy UI on the same origin; the next step is a native port of these controls. No simulation algorithms are implemented in React.

The Python web server serves static export assets at /_next/ and old controls at /legacy. There is no separate API server, proxy, CORS or public binding. Local access checks retained.

## Optional foundation-model expert (TabPFN-3)

The default runtime does not install PyTorch/TabPFN or download model weights. TabPFN runs locally; market feature data is not sent to Prior Labs. **Important licensing restriction:** TabPFN-3 model weights are distributed under a non-commercial license. Use this optional expert only for personal/research evaluation unless Prior Labs has granted the required commercial license. Do not enable it in a commercial betting workflow without confirming the license. To enable the 2026 foundation-model expert, install a PyTorch build matching the local GPU from https://pytorch.org/get-started/locally/, then run `python -m pip install -r requirements-foundation.txt`. Run `START_FOUNDATION_WINDOWS.bat` after installing the dependencies; it sets `QUANT_ENABLE_TABPFN=1` for that session. On first training, TabPFN may require Prior Labs sign-in/license acceptance and downloads its checkpoint; subsequent runs reuse the local checkpoint and fitted model. The expert starts after 200 confirmed markets, retrains every 50 new resolutions, trains on two equally weighted views per market (early and late), runs in the background, and is throttled to one inference every five seconds per market. TabPFN 8.2.0 provides the TabPFN-3 checkpoint; its model weights require separate license acceptance. If it is unavailable or fails, the other experts continue normally. Do not enable it unless you accept the model license and have installed the matching PyTorch build.

## GitHub build
The branch esports-quant-efferd-ui is built by .github/workflows/quant-efferd-build.yml. The Esports-Quant-0.3.6 artifact contains the runtime package at the ZIP root, including START_WINDOWS.bat, SETUP_PYTHON_WINDOWS.bat and the compiled frontend under frontend/out; extract it once and launch from that folder. Fresh installs default to 20 minutes; the old saved 300-second default is migrated once. Browser screenshots are uploaded separately as Esports-Quant-visual-QA-0.3.6.

## Validation and limitations
- Python unit tests cover multi-snapshot capture, order-flow features, per-market weighting, model persistence, drift reporting, chronological event-group LightGBM validation, prequential scoring and demo/replay isolation. TabPFN is optional and its external checkpoint/license flow is not exercised in CI.
- Next.js dependency-aware typecheck and production static build passed.
- Local HTTP smoke test and Chromium browser checks passed at 1728×900, 1366×768, 1024×768 and 390×844 in all three themes.
- The downloadable runtime artifact includes START_WINDOWS.bat and frontend/out at their expected relative paths. Python dependencies are installed into a local .venv on first launch. The learner persists state in learning_model_v3.json, learning_river_v3.pkl, learning_lgbm_v3.txt and learning_history_v3.jsonl in the runs root; these files survive new sessions. If enabled, TabPFN is stored in learning_tabpfn_v3.pkl.

---

# Esports Quant 0.2.6 — Efferd Dashboard 3

Запуск Windows: распакуйте весь архив, запустите `START_WINDOWS.bat` из корня. Python 3.12 и websockets, как в предыдущих версиях. Node.js, Bun, npm не требуются.

Интерфейс полностью переразмечен по предоставленному `dashboard-3-v1.zip` (Efferd dashboard-3 / app-shell-3): исходные светлые и тёмные OKLCH-токены из app/globals.css, inset sidebar 16rem с компактным режимом 3rem, заголовок 56px, четырёхколоночная сетка KPI, area-график с соседней лентой операций, карточки с тонкой границей и без тяжёлых теней. Цветная тема — собственное расширение палитры. Это статический порт HTML/CSS/JS для существующего Python HTTP-сервера, не сборка React/Next.js. Geist заменён локальным системным шрифтом.

Кнопка «Итоги» открывает прокручиваемое модальное окно: последние 200 подтверждённых расчётов рынков, число за всю сессию. Данные записываются в report.json и events.jsonl. Расчёты карт и матчей отдельно; не считаются сделки и неподтверждённые результаты. Ограничение предыдущих версий сохраняется: пропущенное уведомление о расчёте не восстанавливается из REST.

Математика, конфигурация и источники котировок сохранены. Только виртуальные операции.

---

# Esports Quant 0.2.5: лента виртуальных исполнений

Обзор: график и состояние сессии слева, последние 100 исполнений справа. Зелёная покупка показывает фактическую виртуальную стоимость с расходами; красная продажа — чистое зачисление. Расчёт при завершении рынка выделен отдельно. В Live время локальное, до десятых секунды по времени события движка; в Demo — относительное время симуляции. Заявки без исполнения не отображаются. Лента не увеличивает объём записи стаканов.

# Esports Quant 0.2.3: динамический каталог Live

- Автоматический повторный поиск: через 60 секунд после начального или предыдущего завершённого поиска; один фоновый поиск одновременно. Время HTTP-запросов добавляется к интервалу. Во время поиска уже подключённые котировки обрабатываются. Если рынков нет на старте, режим «Авто» ожидает новые, не сбрасывая банк.
- Обновление подписок через `operation: subscribe` / `unsubscribe` на существующем WebSocket. Новые рынки требуют полного снимка стакана. После разрыва подключается актуальный список. При любой неполной Gamma-выборке предыдущий каталог сохраняется; частичный ответ больше не может незаметно снять активные рынки.
- Лимит исходов действует одновременно, а не на все события за сессию. Обе стороны новых двухисходных рынков подключаются вместе. Рынки с открытой позицией или ожидающей заявкой имеют приоритет при распределении мест. Если рынок исчезает из результата, новые входы запрещены, виртуальная ожидающая покупка отмечается как ненаблюдаемая, открытая позиция и заявки выхода сохраняются. Открытая позиция может занимать слот до подтверждённого закрытия или расчёта. Отсутствие рынка не считается доказательством проигрыша или завершения. Пропущенный WebSocket-расчёт восстанавливается отдельной сверкой Gamma: закрытый рынок, совпадающие токены и однозначные цены 1/0; отменённые и неоднозначные рынки не рассчитываются.
- Автоматический режим допускает новые события; ручной сохраняет белый список событий. Ротация сохраняет банк, сделки, статистику и историю попыток. Снятые стаканы и ценовые истории удаляются из оперативной памяти; метаданные и история совершённых операций сохраняются до конца сессии. В отчёте и CSV есть число уникальных событий, рынков, добавленных и снятых исходов, ошибок поиска и рынков только для сопровождения.
- В диагностической записи сохраняются события `catalog` для воспроизведения ротации. В компактном журнале сохраняются изменения каталога с метаданными новых рынков, но не все стаканы. CLI: `live --refresh 60`; `--refresh 0` отключает обновление; `--markets` оставляет явный статический список. UI использует 60 секунд.
- Реальные динамические подписки проверяются пользователем в Live; локальные тесты дополнительно имитируют молчащий half-open socket, watchdog, повторную подписку, сверку расчётов через Gamma и отказ от неполного каталога. CLOB heartbeat: application-level `PING` каждые 9 секунд; 30 секунд без входящих кадров приводят к переподключению с jittered exponential backoff. Источник протокола: https://github.com/Polymarket/agent-skills/blob/main/websocket.md#dynamic-subscribe--unsubscribe .

# Esports Quant 0.2.2: длительные виртуальные сессии

- Live: от 1 секунды до 48 часов в UI; быстрые кнопки 1/6/24/48 ч. Демо до 1 часа (искусственные данные, не реальное ожидание).
- По умолчанию компактный трекинг: не сохраняет сырые стаканы, но обрабатывает их как раньше. `timeline.csv`: накопленные показатели каждого портфеля примерно раз в минуту по рыночному или реальному времени, плюс финальная точка при новом timestamp. `report.json`: атомарная промежуточная запись и финальный отчёт. `session.json`: параметры запуска и исходные рынки. `events.jsonl`: журнал событий движка до 32 МиБ; при превышении лимита дальнейшие записи опускаются, счётчик виден в отчёте. Диагностический режим дополнительно сохраняет `tape.jsonl` до 256 МиБ; после лимита запись прекращается, а симуляция продолжается. Усечённая запись непригодна для полного replay; CLI проверяет соседний report.json. Не переносите tape отдельно от отчёта. Компактный режим не предназначен для воспроизведения сделок по сырым котировкам.
- Архив последних 100 отчётов доступен во вкладке «Отчёты и журнал», включая предыдущие запуски сервера. Каждый сеанс лежит в `runs/<run_id>/`. Старые файлы не удаляются автоматически; ограничения на журнал действуют на одну сессию. График в памяти до 1200 точек, журнал UI до 100 событий, выборки задержек входа/выхода до 10000 последних наблюдений каждая. P95 теперь относится к этим выборкам при превышении лимита. Снимки не влияют на сигналы и исполнение.
- Браузер можно закрыть, но процесс Python/консоль должны оставаться запущенными; выключение или сон ПК прерывает либо приостанавливает сбор. После аварийного завершения виден последний сохранённый отчёт (обычно до минуты отставания, не гарантия при сбое диска). Возобновления портфеля после перезапуска нет. Не закрытые позиции в финальном отчёте не считаются реализованной прибылью.
- CLI: `python -m esports_quant --tracking compact live --seconds 172800`; `--tracking full` для диагностики (ограниченная запись). Ранее записанные полные tape остаются совместимыми.

# Esports Quant 0.2.1 — виртуальный исследовательский терминал

**PAPER ONLY.** Live использует публичные котировки; исполнение виртуальное. Реальных ордеров, кошельков и депозитов нет. Прибыльность не подтверждена.

## Windows

Python 3.10+ (рекомендуется 3.12). Распакуйте в отдельную папку, запустите `START_WINDOWS.bat`. Если нужно, один раз установите `python -m pip install -r requirements.txt`. Откройте http://127.0.0.1:8765. Для диагностики: `python -m esports_quant discover`; для CLI-симуляции: `python -m esports_quant live --seconds 120`. Для тестов: `python -m unittest discover -s tests -v`. Не требуется запускать CLI перед UI.

## Интерфейс

**Обзор:** задайте банк, способ расчёта позиции, источник и длительность. «Авто» сразу запускает виртуальную сессию: Standard, Momentum/Reversal/Imbalance, общий банк, автоматический отбор до выбранного лимита исходов (по умолчанию 120), карты и матчи в выбранных дисциплинах. Банк, выбранный режим размера позиции, дисциплины, источник и длительность сохраняются. Auto сбрасывает ручные фильтры событий, параметры стратегии и расширенные параметры в стандартные; FDM выбирается вручную. «Ручной запуск» использует текущие настройки. Оба доступны в верхней панели. Нет обученного автоматического подбора стратегии.

Вкладки «События», «Настройки», «Отчёты и журнал» содержат существующие функции; основные параметры капитала остаются на «Обзоре». В режиме фиксированной суммы показывается только сумма, в адаптивном — только минимум и максимум, в процентном — только процент. Неактивные поля не влияют на расчёт бюджета; перед отправкой UI нормализует совместимые значения для прежнего API. Значения других режимов остаются в форме при переключении. Используется автономная локальная компоновка по мотивам Tabler (https://github.com/tabler/tabler) и AdminLTE (https://github.com/ColorlibHQ/AdminLTE); оригинальные пакеты не встроены из-за отсутствия DNS-доступа. Никаких CDN, Node.js или новых зависимостей для запуска.


- Банк и базовая позиция независимы. Например, $1000 и $10. Профили Standard/High Turnover/High Risk больше не заменяют заданную сумму позиции. Числовые параметры фиксированы на время сессии.
- Режимы размера: фиксированные доллары; процент от стартового банка; адаптивная сумма между минимумом и максимумом по **некалиброванной силе сигнала**. Последний режим не является вероятностью выигрыша или обученной уверенностью. Фактическая виртуальная заявка ограничена доступным капиталом, лимитами и глубиной; может быть меньше выбранной суммы. Режим процента не реинвестирует прибыль автоматически.
- «Мои профили»: сохранение нескольких именованных конфигураций в браузере, загрузка, сброс текущей настройки. При смене папки на том же адресе браузер может сохранить настройки старой версии. При необходимости нажмите «Сбросить».
- Общий банк для всех выбранных событий или независимые сравнительные портфели. «Три базовые» означает Momentum, Reversal, Imbalance. FDM выбирается отдельно в глобальной стратегии или для события; в сравнительном режиме FDM нужно выбрать до старта (добавляется четвёртый портфель). При выборе только FDM остальные портфели не получают новые сигналы для данного события.
- CS2, LoL, Dota 2, Valorant, футбол, баскетбол, теннис и хоккей. Бинарные рынки победителя карты/матча. Трёхисходные рынки, тоталы и форы не поддерживаются. Обнаружение новых дисциплин на реальном API не подтверждено.
- Автоматический выбор при старте или ручной выбор после обновления списка. Во время сессии можно включать/выключать подписанные события и менять стратегии без обнуления банка. Изменения применяются к новым входам; открытые позиции и отправленные заявки сохраняются. Новые матчи подключаются автоматически в Live, при ручном выборе их можно разрешить через вкладку событий.
- Стоп сессии прекращает сбор, не закрывает позиции по вымышленным ценам. Отчёт и лента сохраняются в `runs/<run-id>/`.

## FDM: экспериментальная модель

Эвристика по наблюдаемой просадке и последующему частичному восстановлению mid-price. Никаких будущих цен в сигнале. Стороны: обе, фаворит/аутсайдер по первому доступному снимку (это не обязательно предматчевая вероятность). По умолчанию допускается максимум 3 исполненных входа на один бинарный рынок. Каждая следующая позиция рассчитывается от общего режима размера и дополнительно умножается на 0,8 от предыдущего уровня: например, $10 → $8 → $6,40. Это снижение риска, а не мартингейл. По умолчанию после первой прибыльной закрытой позиции новые входы прекращаются. Пользователь может выбрать другой режим завершения, но предел в 3 попытки остаётся. Одновременно только одна FDM-позиция или заявка на бинарный рынок. При переключении стратегии уже открытая позиция сохраняет метку исходной стратегии. После закрытия требуются новые наблюдения. Для старых записей replay сохраняет прежнюю семантику FDM. Нужна отдельная обучающая выборка и калибровка.

## Исправления модели

- Рыночная оценка по mid-price отделена от ликвидационной оценки по доступным заявкам. При пропуске котировки рыночная оценка использует последний известный mid (или себестоимость, если mid не был известен); число таких позиций отображается отдельно. При неполной оценке не обновляются пик/просадка и не срабатывает новый стоп по рыночной оценке. Ликвидационная оценка недоступную глубину по-прежнему учитывает как ноль. Это не гарантия ликвидности и не реализованный убыток.
- При входе проверяются предполагаемые расходы полного цикла с учётом текущей ликвидационной цены и стресс-цены отправленного лимита. Если они исчерпывают заданную долю порога стопа (по умолчанию 80%), вход не отправляется. Настоящее ухудшение цены после отправки может всё равно привести к немедленному выходу. Фильтр не гарантирует прибыль.
- Сигнальная история агрегируется по 100-мс интервалам (последнее наблюдение каждого интервала). Исполнение и учёт продолжают обрабатывать все обновления стакана. Это изменение эвристики, а не эквивалент старого алгоритма.
- Комиссии непрерывные, без биржевого округления; моделируемое исполнение и глубина не являются точным воспроизведением CLOB. Восстановление глубины — отдельный параметр чувствительности. Наблюдаемые данные не доказывают реальную исполнимость.

## Проверка и ограничения

138/138 автоматических Python-тестов проходят в CI. Также проходят Next.js typecheck и production build, HTTP- и Chromium smoke-тесты. Это подтверждает технические сценарии, но не прибыльность. Гибридный learner остаётся shadow-only и получает только микроструктуру CLOB, без live-телеметрии матча; FDM остаётся эвристикой. Положительное EV пока не доказано. Предыдущая 20-минутная paper-сессия ещё не разобрана: её полный архив не приложен. Реальное исполнение CLOB, актуальные комиссии и точное определение стадии карты не подтверждены.

## 0.2.0: FDM scenario laboratory

In Settings → FDM choose the model: legacy (control), Low Risk, Balanced, High Risk. The Standard/Low Risk/High Risk presets set the corresponding new FDM model, but you still need to select FDM and use manual launch. Auto preserves its previous three-strategy baseline behavior. New config field `fdm_model` defaults to `legacy` for existing profiles and tapes.

New models estimate separate dimensionless scores for recovery, continuation, noise and execution risk, using causal price history, ordered peak-to-trough drop, rebound, relative recovery speed, depth and imbalance, costs, price variation during modeled delay and synchronous complementary quotes. These are untrained heuristic scores, not calibrated probabilities. No game telemetry, OFI event-flow reconstruction or trained model is included.

Compare identical tapes without parameter tuning:

```cmd
python -m esports_quant.research_compare runs\live-SESSION\tape.jsonl
```

All four variants get independent virtual banks and the same recorded configuration except the FDM model. Policy changes in the source tape are ignored, as this is a controlled FDM-only comparison. Signal counts are correlated evaluations, not independent samples. Results include `entry_filters` (first rejection reason per attempt). The first synchronized binary pair defines the observed reference favorite, not a confirmed pre-match favorite.

Full recorded session comparison: 113033 records; legacy/high: 2 entries, 1 closure, +0.2111 realized, 100.1201 mark, 99.7791 liquidation; low/balanced: 0 entries. Not a profitability improvement. No tuning on this tape.

Remaining limitations: no dynamic discovery, game telemetry, true pre-match reference, fee rounding, out-of-sample validation, real execution; risk valuation with stale positions and dynamic take-profit not changed in this iteration.

## 0.2.1: очередь приоритета виртуального капитала

Новые сессии из UI и поставляемого config.json используют окно сбора сигналов 0,25 с. Наблюдения одной позиции заменяются свежими, затем кандидаты каждого портфеля сортируются по убыванию оценки. Индекс качества: 65% нормализованная сила сигнала, 25% запас относительно допустимых расходов немедленной ликвидации, 10% доля доступного размера. Это экспертная эвристика, НЕ прогноз вероятности, EV или доходности. Все прежние проверки входа сохраняются. Ранжирование не использует будущих цен.

Резерв по умолчанию — 25% от лимита общей открытой экспозиции, не от полного банка. Например, банк $1000, Standard (20% экспозиции): обычные кандидаты могут занять до $150, сильные — до общего лимита $200. Порог сильного сигнала 0,65. Уже открытые позиции и отправленные заявки не отменяются для освобождения резерва. Высокоприоритетные заявки могут израсходовать весь разрешённый лимит, поэтому будущие сделки не гарантированы. Окно не является гарантией задержки: на редком потоке обработка может ждать следующего обновления или штатного heartbeat (около секунды).

Настройки → расширенные параметры: окно приоритета (0 отключает очередь), резерв и порог. «Авто» использует стандартные параметры очереди; ручной запуск позволяет менять их. «Авто» больше не перезаписывает выбранный лимит исходов. Отчёт содержит ranking, entry_filters.priority_reserve и оценку/уровень приоритета в entry_request. Смена политики, разрыв потока и разрешение рынка удаляют соответствующие кандидаты. Старые ленты без rank_window воспроизводятся без новой очереди; для проверки с ней укажите --config config.json перед replay.

Ограничения: рынок не прогнозируется независимо, нет обученных оценок. Не подтверждена прибыльность или преимущество ранжирования на новых реальных данных. Реальных ордеров нет.


## 0.2.8
Native Efferd quick-launch card: bank, fixed/ranged/percentage sizing, maximum spread, Live/Demo, portfolio mode, duration, FDM toggle and four model choices. FDM replaces the three base strategies using the existing policy; no engine or model changes. Quick launch uses the existing API defaults and saved discipline/limit/tracking preferences.


## 0.2.10
- Risk guard now uses executable liquidation value (fees, slippage and available depth), not midpoint. A stale or insufficiently liquid position activates a data guard that blocks new entries; the global loss limit continues to evaluate using last known liquidation marks instead of silently suspending itself.
- Delayed entries are rechecked against the execution-time spread and, when full exit depth is visible, round-trip friction. Rejected orders are logged.
- Take-profit is capped at a configurable fraction of the position's theoretical maximum binary payout; entries with non-positive upside even at a $1 settlement are rejected.
- Taker fees now use five-decimal USDC rounding and five-decimal USDC rounding; amounts that round below 0.00001 are zero. The book walker rounds each consumed price level as one aggregate fill; individual counterparty-level rounding remains unobservable from public depth snapshots.
- Compact event logs now retain signal candidate score/strength, rank, spread/depth, fee rate, entry/exit conditions and closed-cycle P&L. Scores remain heuristics, not probabilities; this release does not claim a positive trading edge.

## 0.2.9
Fix intrinsic card height and scroll container; quick launch adapts to actual available width. CI checks the geometry of every visible launch control, vertical scrolling, three themes and desktop/mobile viewport sizes before running the existing end-to-end paper sessions. No calculation changes.
