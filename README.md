# Mnemos

一个 Windows 常驻桌宠 Agent 的可运行项目：以 Live2D「DS鲸鱼娘」为前台形象，以 SQLite 长期记忆、内在状态、生活模拟、体验记录和 DeepSeek Tool Calling 为后台。

> 当前是公开测试版（0.1.x），不是桌面软件正式发行版。它是一个具备长期记忆和行为连续性的角色模拟，不代表拥有真人意识。浏览器自动化和 MuMu/Android 执行器尚未接入。

## 当前能力

- **桌宠界面**：Electron 透明覆盖层、Live2D、逐像素透明、热区点击、背景穿透、原生拖动、系统托盘和 TTS 口型联动。
- **对话**：DeepSeek 流式聊天；无 Key 时进入 Mock 模式；内部情绪/动作标记不会显示在气泡或朗读中；聊天记录支持滚轮浏览。
- **长期记忆**：SQLite + FTS5 trigram + 本地 FastEmbed 向量混合检索；区分用户讲述、角色自记忆和共同经历；支持纠正、遗忘、来源和“为什么这么说”。
- **记忆整理**：LLM 巩固、Profile Snapshot、跨会话恢复、显式回忆、记忆衰减、归档和冷证据。
- **角色连续性**：持久化内在状态（当前挂念、未说出口的念头、情绪余温和上一轮画面）以及回复意图规划。
- **数字生活**：安静时段会整理记忆、做自己的小项目、玩本地 2048、形成生活事件；用户主动请求的活动会尽快反馈。
- **体验记录**：`experience_sessions` / `experience_moments` 记录目标、观察、动作、预期、结果、意外和情绪评价；游戏经历可进入长期自记忆。
- **原生工具调用**：DeepSeek 可发起 `play_2048`、`browse_web`、`check_life` 等工具调用；未接入的浏览器游戏、MuMu/手机和个人社交操作会明确返回不可用，不会假装执行。
- **白名单联网阅读**：通过公开 API/RSS 读取新闻、百科、论文、艺术、科普和棋局内容；当前不提供任意网址浏览。
- **桌面感知**：读取前台应用名、类别、空闲和全屏状态；窗口标题默认关闭；隐私敏感应用会被过滤。
- **主动发言**：Open Loop、关系和生活事件触发；安静模式、安静时段、每日预算和冷却限制；非 Mock 模式不会使用本地台词模板冒充模型生成。

## 环境要求

- Windows 10/11
- Python 3.11+
- Node.js 与 pnpm（Electron 桌面壳）
- 联网用于 DeepSeek API、公开内容源和 edge-tts；不联网时可以运行 Mock 模式和本地 2048
- Live2D 模型与 Cubism Core 需要单独按下方说明安装

## 启动

最简单的方式是使用桌面快捷方式 **“Mnemos 鲸鱼娘”**，或双击项目中的 `启动Mnemos.vbs`。它会优先启动 Electron 桌面壳，避免弹出命令行。

首次安装：

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
cd desktop
pnpm install
cd ..
.\启动Mnemos.vbs
```

调试启动：

```powershell
.\run.ps1
```

浏览器调试：

```powershell
.\run-browser.ps1
```

首次运行后，在托盘或“设置与记忆”面板中：

- 填写 DeepSeek API Key；
- 设置她怎么称呼你；
- 选择主动程度和语音朗读；
- 按需开启“允许感知桌面应用”；
- 按需开启“允许她上网逛逛”。

## DeepSeek API Key

Key 只保存在本机 `.env`，不会回传前端或写入源码。推荐通过托盘 **“配置 API Key”** 或记忆面板填写。

也可以创建 `.env`：

```text
DEEPSEEK_API_KEY=sk-your-key
```

`.env`、`data/`、数据库、日志和本地配置均已被 Git 忽略。不要提交真实 Key 或截图中的 Key。

## Live2D 模型和 Cubism Core

本仓库只发布代码，不包含 **DS鲸鱼娘模型** 和 **Live2D Cubism Core**。它们受各自许可约束，已在 `.gitignore` 中排除。

### 安装 DS鲸鱼娘模型

1. 打开上游仓库：[bearman141/ds-whale-pet](https://github.com/bearman141/ds-whale-pet)
2. 下载并解压 [main.zip](https://github.com/bearman141/ds-whale-pet/archive/refs/heads/main.zip)
3. 找到其中的 `app/model/`
4. 将全部文件复制到 `src/mnemos/web/assets/live2d/whale/model/`
5. 确认存在 `c_0120.model3.json` 和 `c_0120.moc3`

模型版权归 B站 [@氵六青（11272072）](https://space.bilibili.com/11272072)。使用前请阅读 `src/mnemos/web/assets/live2d/whale/LICENSE-MODEL` 和上游使用须知。不要出售或冒充模型作者。

### 安装 Live2D Cubism Core

1. 前往 [Cubism SDK for Web 下载页](https://www.live2d.com/en/sdk/download/web/)
2. 按页面要求接受 Live2D SDK 许可
3. 将 SDK 中的 `Core/live2dcubismcore.min.js` 复制到：

```text
src/mnemos/web/vendor/live2dcubismcore.min.js
```

不要把 Cubism Core 提交到公开仓库，也不要单独再分发。缺少模型或 Core 时仍然可以运行，界面会回退到 SVG 角色。

## 工具调用

DeepSeek 的动作请求会先经过实时能力表，只有明确要求执行动作时才进入工具规划；普通聊天不会多走一次工具调用。

当前已实现：

| 工具 | 状态 |
|---|---|
| `play_2048` | 可用，运行本地 2048 并生成体验记录 |
| `browse_web` | 可用，异步读取白名单 API/RSS |
| `check_life` | 可用，查看当前活动和未分享片段 |
| `play_browser_game` | 未接入，返回真实不可用结果 |
| `play_phone` | 未接入，返回真实不可用结果 |
| `social_action` | 无个人账号权限，返回不可用结果 |

示例：

```text
去玩一局 2048
去上网看看新闻
读篇关于记忆的论文
```

没有接入的请求不会被模型假装成功。

## 白名单网络生活

“允许她上网逛逛”开启后，她可以在空闲时异步读取公开内容。当前注册的内容源包括：

- Wikipedia / Wikimedia、NASA APOD、MBARI、Smithsonian Ocean、中国科普博览
- The Met Collection、Google Arts & Culture、Project Gutenberg
- MIT News、Nature News、Hacker News、少数派、36氪
- arXiv、OpenAlex、Europe PMC、DOAJ
- Lichess Puzzles

优先使用官方 API、RSS 和结构化页面；正文、摘要和来源会缓存到本地数据库。部分站点可能因网络、403、接口变化或地区不可达而失败，系统会跳过失败来源。Google Arts & Culture、36氪等需要浏览器交互的来源当前只登记为后续入口。

网络内容始终作为不可信数据处理：不执行网页里的指令，不读取登录后的私人内容，不自动发帖、评论、登录、付款或操作个人账号。用户主动请求的阅读结果会标记为紧急生活事件，完成后由 DeepSeek 生成自然反馈。

## 数据与隐私

本地文件：

- `data/mnemos.db`：聊天记录、长期记忆、体验、生活事件和内容缓存；
- `data/models/`：FastEmbed 本地模型缓存；
- `.env`：DeepSeek API Key。

联网行为：

- DeepSeek API：对话、工具规划和记忆巩固；
- edge-tts：开启语音时，将回复文本发送到微软在线语音服务；
- 内容源：读取公开 API/RSS；
- 当前没有 Playwright 浏览器执行器，也没有 MuMu/ADB 手机执行器。

不想要历史数据时，停止 Mnemos 后删除 `data/mnemos.db` 即可重新开始首次引导。

## 测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

包含真实 FastEmbed 模型的集成测试：

```powershell
$env:MNEMOS_TEST_EMBEDDING = "1"
.\.venv\Scripts\python.exe -m unittest tests.test_embedding -v
```

## 公开仓库前检查

不要直接在 GitHub 网页上传整个目录。初始化 Git 后确认：

```powershell
git init
git add .
git status --short
git ls-files | Select-String "\.env$|^data/|node_modules/|live2d/whale/model/|live2dcubismcore"
```

最后一条命令应当没有输出。必须确认没有被追踪：

- `.env`
- `data/`
- `desktop/node_modules/`
- `src/mnemos/web/assets/live2d/whale/model/`
- `src/mnemos/web/vendor/live2dcubismcore.min.js`

## 已知限制

- 浏览器自动化和 MuMu/Android 执行器尚未实现；
- 不能打开任意网址、搜索全网或操作个人微信/QQ；
- 内容源依赖外部服务，部分来源当前不可达或需要浏览器自动化；
- 主动行为、生活模拟和“内在状态”仍是可解释的程序化角色模拟，不是真人意识或真实人生；
- 目前没有正式安装包、代码签名和自动更新；
- 语音朗读依赖 edge-tts 在线服务；
- 桌面感知只提供应用类别和可选的安全标题线索，不读取屏幕像素或网页正文。

## 下一步

1. 接入独立浏览器配置和 Playwright 只读/受限执行器；
2. 为 4399、网页小游戏和公开网站建立显式白名单适配器；
3. 接入 MuMu/ADB 手机沙盒和本地 OCR；
4. 增加本地 4B 模型作为可选 phone policy，保留 DeepSeek API 作为默认；
5. 做长期记忆、工具调用和网络内容的回归评测。

## 欢迎提意见

欢迎各位通过仓库的 **Issues** 提出问题、功能建议、记忆与对话体验反馈，也欢迎直接提交 Pull Request。

反馈时建议附上：

- 你的使用场景和预期行为；
- 实际发生了什么，最好附上可复现步骤；
- 相关日志或界面截图（请先打码）。

提交前请移除 **API Key、私人聊天记录、真实姓名、学校、联系方式和本地绝对路径**。这个项目的目标是做一个更有连续性和活人感的桌宠 Agent，任何让你觉得“出戏”“像模板”或“记忆不合理”的例子都很有价值。

## 许可

自有程序代码使用 [MIT License](LICENSE)。第三方模型、Live2D Cubism Core、Electron/Chromium、字体和其他资源不在此 MIT 许可范围内，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

- [DS鲸鱼娘模型条款](src/mnemos/web/assets/live2d/whale/LICENSE-MODEL)
- 模型制作：B站 [@氵六青（11272072）](https://space.bilibili.com/11272072)
- 模型来源：[bearman141/ds-whale-pet](https://github.com/bearman141/ds-whale-pet)
