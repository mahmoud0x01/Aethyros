<p align="center">
  <a href="https://aethyros.com"><img src="docs/assets/logo.png" alt="Aethyros" width="200"></a>
</p>

<h1 align="center">Aethyros: ИИ-агент с когнитивной архитектурой</h1>

<p align="center"><b>Ваша же модель + когнитивный слой, работающий в фоне = ваша модель выполняет ту же работу лучше и развивается на ваших собственных проектах.</b></p>

<p align="center">ИИ-агент, который добавляет когнитивные способности вашей модели. Aethyros следит за сессией, вмешивается, когда это важно, и запоминает уроки каждого проекта.</p>

<p align="center">
  <a href="https://github.com/mahmoud0x01/Aethyros/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/mahmoud0x01/Aethyros?style=flat&logo=github&label=stars&color=D4B26A" /></a>
  <a href="https://github.com/mahmoud0x01/Aethyros/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/mahmoud0x01/Aethyros?style=flat&label=release" /></a>
  <a href="https://www.reddit.com/r/aethyros"><img alt="Reddit" src="https://img.shields.io/badge/reddit-r%2Faethyros-FF4500?style=flat&logo=reddit&logoColor=white" /></a>
  <a href="https://aethyros.com"><img alt="Website" src="https://img.shields.io/badge/website-aethyros.com-D4B26A?style=flat" /></a>
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-MIT-16181B?style=flat" /></a>
  <img alt="Platforms" src="https://img.shields.io/badge/platforms-macOS%20%7C%20Linux-25272C?style=flat" />
</p>

<p align="center">
  <a href="README.md">English</a> |
  <a href="README.zh.md">简体中文</a> |
  <a href="README.es.md">Español</a> |
  <a href="README.ru.md">Русский</a> |
  <a href="README.ar.md">العربية</a>
</p>

<p align="center">
  <a href="https://aethyros.com/#compare">
    <img src="docs/assets/session-comparison.svg" alt="Импортёр CSV теряет ведущие нули в идентификаторе. С любым другим агентом на проблему указываете вы. Aethyros замечает повторяющиеся попытки, находит причину и направляет исполнителя, чтобы тест прошёл." width="900">
  </a>
</p>

<p align="center">
  <a href="https://aethyros.com/#demo">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="docs/assets/warehouse-demo.webp">
      <img src="docs/assets/warehouse-demo-zoom.webp" alt="Два чата Aethyros. Aethyros учится избегать двойного учёта складского резерва, а затем направляет исполнителя при добавлении импорта для восстановления данных из CSV." width="900">
    </picture>
  </a>
</p>

---

### Что это

Aethyros запускает на вашем компьютере две модели. **Исполнитель** (worker) выполняет задачу настоящими инструментами:
читает и редактирует файлы, запускает команды, ищет и загружает веб-страницы и пользуется подключёнными вами
MCP-серверами. **Aethyros**, его «мозг», наблюдает за сессией исполнителя в реальном времени. Он в фоне расследует
сбои, проверяет план, вмешивается только с весомым основанием (заметкой, указанием или вопросом к вам), проверяет ответ
до того, как он попадёт к вам, и сохраняет уроки сессии для следующей.

- **Режим Aethyros**: исполнитель под присмотром, с памятью и обучением.
- **Режим Direct**: только исполнитель, когда нужна скорость и ничего больше.

Главная идея Aethyros — **восемь когнитивных интеллектов**: на них построен его мозг, и каждый просыпается в тот момент, когда он нужен, пока работает исполнитель.

---

### Восемь когнитивных интеллектов

Мозг Aethyros построен на восьми когнитивных интеллектах. Каждый просыпается в тот момент, когда он нужен, пока работает исполнитель:

| # | Интеллект | Что делает |
| --- | --- | --- |
| 1 | **Распознавание паттернов** (Pattern recognition) | Узнаёт сбой, который уже видел, и возвращает исправление. |
| 2 | **Абстракция** (Abstraction) | Называет общую картину в начале задачи и превращает завершённые сессии в переиспользуемые принципы. |
| 3 | **Причинное мышление** (Causal reasoning) | Находит первопричину сбоя, а не только симптом. |
| 4 | **Системное мышление** (Systems thinking) | Прослеживает, что правка задевает в других местах: побочные эффекты, сломанные вызовы, поломки ниже по цепочке. |
| 5 | **Метапознание** (Metacognition) | Замечает, когда исполнитель застрял, ходит по кругу или отклоняется от плана. |
| 6 | **Эпистемическая бдительность** (Epistemic vigilance) | Сверяет утверждения с фактами (результатами инструментов, файлами), прежде чем ответ дойдёт до вас. |
| 7 | **Когнитивная гибкость** (Cognitive flexibility) | Меняет подход, когда текущий перестаёт работать. |
| 8 | **Метарассуждение** (Metareasoning) | Решает, о чём стоит думать: приоритеты, сколько времени и токенов потратить. |

---

### Возможности

- **Живая сессия**: ход мыслей виден по мере появления, с реальной длительностью; каждый вызов инструмента — карточка с
  выводом и изменениями; план исполнителя — список задач; вопросы любой из моделей приходят карточками, на которые
  можно ответить прямо в чате.
- **Права доступа по-вашему**: в режиме *Ask* каждая команда, правка файла и действие в браузере ждут вашего
  подтверждения на своей карточке; в режиме *Full access* все они одобряются на время хода. Переключить можно в любой
  момент в строке ввода.
- **Мозг, который не отстаёт**: мелкие сбои (страница с ответом 404, пустой поиск) записываются, но не расследуются;
  расследования делят заданное вами число слотов, выполняются по приоритету, и у каждого есть бюджет времени и вызовов
  инструментов.
- **Видимый контекст**: кольцо в строке ввода показывает, насколько заполнен разговор; когда он превышает заданную вами
  долю, Aethyros сжимает его перед вашим следующим сообщением, или по кнопке *Compact now*.
- **Память**: уроки завершённых сессий (первопричины, исправления, факты о проекте) возвращаются, когда новая задача
  касается того же. Их можно просмотреть и удалить.
- **Любая модель**: подключите провайдера по API-ключу или добавьте любой OpenAI-совместимый эндпоинт. Выбирайте
  уровень рассуждения для каждой модели, если провайдер его поддерживает.
- **Вложения**: перетаскивайте или вставляйте файлы, папки и изображения в строку ввода.
- **Всё локально**: всё работает на `127.0.0.1` со встроенным PostgreSQL; ваши данные остаются в `~/.aethyros`.

---

### Установка

**macOS** (macOS 26 или новее, Intel; на Apple silicon работает через Rosetta 2): скачайте `Aethyros-1.0.0-macOS-x64.zip` со страницы [Releases](https://github.com/mahmoud0x01/Aethyros/releases), распакуйте и переместите `Aethyros.app` в «Программы». Приложение пока не нотаризовано, поэтому при первом запуске macOS блокирует его: откройте **Системные настройки → Конфиденциальность и безопасность** и нажмите **Всё равно открыть** (Open Anyway) либо выполните:

```bash
xattr -dr com.apple.quarantine /Applications/Aethyros.app
```

**Linux** (x86_64, glibc 2.39 или новее: Ubuntu 24.04, Debian 13, Fedora 40 и новее): скачайте `Aethyros-1.0.0-x86_64.AppImage` со страницы Releases и выполните:

```bash
chmod +x Aethyros-1.0.0-x86_64.AppImage && ./Aethyros-1.0.0-x86_64.AppImage
```

К каждому релизу приложен файл `SHA256SUMS` для проверки загрузки.

При первом запуске откройте **Settings** (Настройки), подключите провайдера по API-ключу и выберите модель вверху окна.

---

### Сборка из исходников

Понадобятся [Bun](https://bun.sh) 1.3.14, Node.js 22 или новее и Python 3.12. Клонируйте репозиторий и выполните:

```bash
bun install --ignore-scripts
cd packages/opencode && bun script/build-node.ts                       # the Aethyros Engine
cd ../desktop && ./node_modules/.bin/vite build --config sidecar.vite.config.ts
```

**Приложение для macOS** (Xcode 26 / Swift 6.2):

```bash
cd packages/desktop-native
Scripts/package-macos.sh ~/Desktop/Aethyros.app     # builds, assembles and signs the app
```

**AppImage для Linux** (Rust, [uv](https://docs.astral.sh/uv/) и пакеты разработки WebKitGTK):

```bash
sudo apt install libwebkit2gtk-4.1-dev libgtk-3-dev librsvg2-dev libayatana-appindicator3-dev patchelf file
packages/desktop-linux/build.sh
```

**Тесты сервиса**:

```bash
cd packages/aethyros && uv run pytest -q tests
```

Как части связаны между собой, описано в [руководстве разработчика](docs/aethyros/README.md) и
[архитектуре](docs/aethyros/ARCHITECTURE.md).

---

### Как это работает

```
 You ──▶ Aethyros app ──▶ Aethyros service (Python, embedded PostgreSQL)
                                │
                                ├─▶ Worker session ──┐
                                │                    ├──▶ Aethyros Engine ──▶ your model provider
                                └─▶ Brain sessions ──┘     (tools, MCP, sessions, compaction)
```

| Часть | Где | Что делает |
| --- | --- | --- |
| Движок Aethyros | `packages/opencode`, `packages/desktop` | Запускает сессии моделей с инструментами, правами доступа, MCP-серверами и сжатием контекста на локальном порту. |
| Сервис Aethyros | `packages/aethyros` | Выполняет каждый ход: исполнителя, «линзы» мозга, правила, память и обучение; хранит трассу. |
| Приложение для macOS | `packages/desktop-native` | Нативный интерфейс на SwiftUI. |
| Приложение для Linux | `packages/desktop-linux` | Веб-интерфейс в окне Tauri и хост, который запускает движок и сервис. |

---

### Сообщество

- Reddit: [r/aethyros](https://www.reddit.com/r/aethyros)
- Сайт: [aethyros.com](https://aethyros.com)
- Ошибки и идеи: [Issues](https://github.com/mahmoud0x01/Aethyros/issues)

Мы рады вкладу в проект; сначала прочитайте [CONTRIBUTING.md](CONTRIBUTING.md). О проблемах безопасности сообщайте,
как описано в [SECURITY.md](SECURITY.md).

---

### Станьте одним из первых участников

Aethyros достиг версии 1.0, и те, кто присоединяется сейчас, влияют на то, куда он пойдёт. Есть два способа:

- **Откройте полезный pull request**: исправления, новые тесты, документация, переводы, работа над платформами. Прочитайте [CONTRIBUTING.md](CONTRIBUTING.md), а для чего-то крупного сначала заведите issue, чтобы заранее согласовать подход.
- **Присоединяйтесь к [r/aethyros](https://www.reddit.com/r/aethyros)**: делитесь идеями, сообщайте об ошибках, показывайте сессии, где Aethyros помог или помешал, и обсуждайте, куда ему развиваться. Об ошибках можно писать и в [GitHub Issues](https://github.com/mahmoud0x01/Aethyros/issues).

Первые участники появятся здесь:

<p align="center">
  <a href="https://github.com/mahmoud0x01/Aethyros/graphs/contributors"><img src="https://contrib.rocks/image?repo=mahmoud0x01/Aethyros" alt="Contributors" /></a>
</p>

Если Aethyros вам полезен, [звезда на GitHub](https://github.com/mahmoud0x01/Aethyros) поможет другим его найти.

---

### Лицензия

Aethyros распространяется по [лицензии MIT](LICENSE). Он включает стороннее ПО под собственными лицензиями; см.
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
