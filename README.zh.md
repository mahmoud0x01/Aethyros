<p align="center">
  <a href="https://aethyros.com"><img src="docs/assets/logo.png" alt="Aethyros" width="200"></a>
</p>

<h1 align="center">Aethyros：具有认知架构的 AI 智能体</h1>

<p align="center"><b>同一个模型 + 在后台运行的认知层 = 你的模型把同样的工作做得更好，并在你自己的项目上不断进化。</b></p>

<p align="center">为你的模型增添认知能力的 AI 智能体。Aethyros 旁观会话，在关键时刻介入，并记住每个项目教给它的东西。</p>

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
    <img src="docs/assets/session-comparison.svg" alt="CSV 导入器丢失了标识符的前导零。使用其他智能体时，需要你指出问题。Aethyros 会发现重复尝试，找出原因并指导工作者，直至测试通过。" width="900">
  </a>
</p>

<p align="center">
  <a href="https://aethyros.com/#demo">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="docs/assets/warehouse-demo.webp">
      <img src="docs/assets/warehouse-demo-zoom.webp" alt="两段 Aethyros 对话。Aethyros 学会如何避免重复扣减预留库存，随后指导执行模型添加 CSV 恢复导入功能。" width="900">
    </picture>
  </a>
</p>

---

### 这是什么

Aethyros 在你的电脑上运行两个模型。**工作者（worker）** 使用真实的工具完成你的任务：读取和编辑文件、运行命令、
搜索和抓取网页，并使用你连接的任何 MCP 服务器。**Aethyros** 作为它的“大脑”，实时旁观工作者的会话：在后台调查失败
原因、审阅计划，只在有确凿依据时才介入（一条提示、一条指令，或一个需要你回答的问题），在答案交给你之前进行审阅，
并把本次会话学到的东西留给下一次。

- **Aethyros 模式**：工作者在监督下运行，带有记忆与学习。
- **Direct 模式**：只有工作者，追求速度、别无其他。

Aethyros 的核心理念是**八种认知智能**：它的大脑建立在这八种智能之上，每一种都会在工作者运行时被需要的那一刻唤醒。

---

### 八种认知智能

Aethyros 的大脑建立在八种认知智能之上。工作者运行时，每一种都会在需要的那一刻被唤醒：

| # | 智能 | 作用 |
| --- | --- | --- |
| 1 | **模式识别** (Pattern recognition) | 认出以前见过的失败，并带回当时的修复方法。 |
| 2 | **抽象** (Abstraction) | 任务开始时点明全局，并把已完成的会话提炼为可复用的原则。 |
| 3 | **因果推理** (Causal reasoning) | 找出失败背后的根本原因，而不只是表面症状。 |
| 4 | **系统思维** (Systems thinking) | 追踪一次修改会波及别处的什么：副作用、被破坏的调用方、下游故障。 |
| 5 | **元认知** (Metacognition) | 察觉工作者卡住、陷入循环或偏离计划。 |
| 6 | **认知警觉** (Epistemic vigilance) | 在答案交到你手上之前，用证据（工具结果、文件）核对其中的论断。 |
| 7 | **认知灵活性** (Cognitive flexibility) | 当前做法行不通时，改变思路。 |
| 8 | **元推理** (Metareasoning) | 决定什么值得思考：优先级，以及投入多少时间和多少 token。 |

---

### 功能

- **实时会话**：思考过程实时流式显示并记录真实耗时；每次工具调用都是一张卡片，附带输出与差异；工作者的计划以
  待办清单呈现；任一模型提出的问题都以卡片形式出现，可直接作答。
- **权限由你决定**：*询问（Ask）* 模式下，每条命令、每次文件编辑和浏览器操作都会在卡片上等待你确认；*完全访问
  （Full access）* 模式下，本轮的所有请求都会自动批准。可随时在输入栏切换。
- **跟得上节奏的大脑**：轻微的失败（返回 404 的网页、空的搜索结果）只记录、不调查；各项调查共享你设定的并行数量，
  按优先级运行，并各有时间与工具调用预算。
- **看得见的上下文**：输入栏中的圆环显示对话的上下文用量；超过你设定的比例后，Aethyros 会在你发送下一条消息前
  压缩对话，你也可以随时点击 *立即压缩*。
- **记忆**：已完成会话中的经验（根本原因、修复方法、项目事实）会在之后的任务涉及相同内容时再次出现。你可以查看并
  删除它们。
- **任意模型**：用 API 密钥连接服务商，或添加任何兼容 OpenAI 的接口。在服务商支持时，可为每个模型选择推理强度。
- **附件**：可将文件、文件夹和图片拖放或粘贴到输入栏。
- **本地优先**：所有服务都运行在 `127.0.0.1`，使用内嵌的 PostgreSQL；你的数据保存在 `~/.aethyros`。

---

### 安装

**macOS**（macOS 26 或更高版本，Intel；在 Apple 芯片上通过 Rosetta 2 运行）：从 [Releases](https://github.com/mahmoud0x01/Aethyros/releases) 页面下载 `Aethyros-1.0.0-macOS-x64.zip`，解压后把 `Aethyros.app` 移动到“应用程序”文件夹。应用尚未经过公证（notarize），因此 macOS 会在首次启动时拦截它：打开 **系统设置 → 隐私与安全性**，点击 **仍要打开（Open Anyway）**，或运行：

```bash
xattr -dr com.apple.quarantine /Applications/Aethyros.app
```

**Linux**（x86_64，glibc 2.39 或更高：Ubuntu 24.04、Debian 13、Fedora 40 及更新版本）：从 Releases 页面下载 `Aethyros-1.0.0-x86_64.AppImage`，然后运行：

```bash
chmod +x Aethyros-1.0.0-x86_64.AppImage && ./Aethyros-1.0.0-x86_64.AppImage
```

每个发布版本都附带 `SHA256SUMS` 文件，可用来校验下载内容。

首次启动时，打开 **设置（Settings）**，用 API 密钥连接一个服务商，然后在窗口顶部选择模型。

---

### 从源码构建

需要 [Bun](https://bun.sh) 1.3.14、Node.js 22 或更高版本以及 Python 3.12。克隆仓库后执行：

```bash
bun install --ignore-scripts
cd packages/opencode && bun script/build-node.ts                       # the Aethyros Engine
cd ../desktop && ./node_modules/.bin/vite build --config sidecar.vite.config.ts
```

**macOS 应用**（Xcode 26 / Swift 6.2）：

```bash
cd packages/desktop-native
Scripts/package-macos.sh ~/Desktop/Aethyros.app     # builds, assembles and signs the app
```

**Linux AppImage**（需要 Rust、[uv](https://docs.astral.sh/uv/) 以及 WebKitGTK 开发包）：

```bash
sudo apt install libwebkit2gtk-4.1-dev libgtk-3-dev librsvg2-dev libayatana-appindicator3-dev patchelf file
packages/desktop-linux/build.sh
```

**服务测试**：

```bash
cd packages/aethyros && uv run pytest -q tests
```

各部分如何协同，请参阅 [开发者指南](docs/aethyros/README.md) 与 [架构说明](docs/aethyros/ARCHITECTURE.md)。

---

### 工作原理

```
 You ──▶ Aethyros app ──▶ Aethyros service (Python, embedded PostgreSQL)
                                │
                                ├─▶ Worker session ──┐
                                │                    ├──▶ Aethyros Engine ──▶ your model provider
                                └─▶ Brain sessions ──┘     (tools, MCP, sessions, compaction)
```

| 组件 | 位置 | 作用 |
| --- | --- | --- |
| Aethyros 引擎 | `packages/opencode`、`packages/desktop` | 在本地端口上运行模型会话，提供工具、权限、MCP 服务器与上下文压缩。 |
| Aethyros 服务 | `packages/aethyros` | 运行每一轮对话：工作者、大脑的各类审视视角、规则、记忆与学习，并保存完整轨迹。 |
| macOS 应用 | `packages/desktop-native` | 原生 SwiftUI 界面。 |
| Linux 应用 | `packages/desktop-linux` | 运行在 Tauri 窗口中的网页界面，以及启动引擎和服务的宿主程序。 |

---

### 社区

- Reddit：[r/aethyros](https://www.reddit.com/r/aethyros)
- 官网：[aethyros.com](https://aethyros.com)
- 问题与建议：[Issues](https://github.com/mahmoud0x01/Aethyros/issues)

欢迎贡献，请先阅读 [CONTRIBUTING.md](CONTRIBUTING.md)。如需报告安全问题，请参阅 [SECURITY.md](SECURITY.md)。

---

### 成为早期贡献者

Aethyros 已发布 1.0，现在加入的人会影响它的走向。有两种方式参与：

- **提交一个有用的 Pull Request**：修复、新增测试、文档、翻译、平台适配。请先阅读 [CONTRIBUTING.md](CONTRIBUTING.md)；较大的改动请先开一个 issue，先就思路达成一致。
- **加入 [r/aethyros](https://www.reddit.com/r/aethyros)**：分享想法、报告错误，展示 Aethyros 帮上忙或碍了事的会话，一起讨论它该往哪里发展。错误也可以提交到 [GitHub Issues](https://github.com/mahmoud0x01/Aethyros/issues)。

早期贡献者会出现在这里：

<p align="center">
  <a href="https://github.com/mahmoud0x01/Aethyros/graphs/contributors"><img src="https://contrib.rocks/image?repo=mahmoud0x01/Aethyros" alt="Contributors" /></a>
</p>

如果 Aethyros 对你有用，欢迎在 [GitHub 上点一个 star](https://github.com/mahmoud0x01/Aethyros)，让更多人发现它。

---

### 许可证

Aethyros 以 [MIT 许可证](LICENSE) 发布。其中包含遵循各自许可证的第三方软件，详见
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。
