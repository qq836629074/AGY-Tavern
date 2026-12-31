<div align="center">

<img src="web/app_icon.png" alt="AGY-Tavern Logo" width="88" />

# AGY-Tavern

**零依赖全端 AI 互动酒馆 × Legado 书源穿书阅读器 × Galgame 视觉小说工作台**

*纯 Python 3.10+ 标准库 + 原生前端 · Windows 便携免装 & Android 离线 APK · 98%+ 前缀缓存 · 100% 本地隐私*

[![Version](https://img.shields.io/badge/Release-v0.8.3-7c5cff?style=for-the-badge)](https://github.com/qq836629074/AGY-Tavern/releases/latest)
[![Android](https://img.shields.io/badge/Android-APK%20Ready-3ddc84?style=for-the-badge&logo=android&logoColor=white)](https://github.com/qq836629074/AGY-Tavern/releases/latest)
[![Python](https://img.shields.io/badge/Python-3.10%2B%20Stdlib-3776ab?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/Dependencies-Zero-00c896?style=for-the-badge)](#-为什么选择-agy-tavern)
[![Tests](https://img.shields.io/badge/Unit%20Tests-284%2F284%20Passing-2ea44f?style=for-the-badge)](#-运行单元测试)
[![License](https://img.shields.io/badge/License-MIT-f5a623?style=for-the-badge)](LICENSE)

[✨ 视觉特性](#-视觉与核心玩法一览) · [🗺️ 八大模块](#-两大入口--八大核心模块全景) · [🆕 v0.8.3 亮点](#-v083-新人体验--阅读排版--记忆稳态--楼层-cg-全面进化版) · [🚀 30秒开玩](#-快速开始) · [🌌 CLI 协同](#-antigravity-协同-cli) · [🧪 单元测试](#-运行单元测试)

<br />

<img src="docs/images/hero_stage.jpg" alt="AGY-Tavern Galgame 舞台与星夜剧场主视觉" width="100%" />

</div>

> [!TIP]
> **新人 5 分钟丝滑入坑**：Windows 解压即玩、Android 装 APK 离线即开；内置 **🆓 0 元免费试玩渠道**（智谱 GLM / 硅基流动免费模型）与 **DeepSeek 高性价比主力** 一键快配，支持直接挑内置剧本秒玩，或看小说看到任意章一键「✨ 从本章穿书开团」。

---

## 💡 为什么选择 AGY-Tavern？

**AGY-Tavern** 是一套面向小说读者、角色扮演玩家与创作者的 **双形态本地 AI 互动引擎**：
- **想轻松看书 + 随时穿书？** 打开 **`/m` 极简书架与阅读器**，导入本地小说或 **Legado 在线书源**，享受横屏双栏对称排版与原生离线听书，读到任意章节一键「✨ 从本章穿书开团」，零门槛无缝接管剧情。
- **想深度导演跑团？** 切入 **完整工作台**，解锁 SillyTavern 兼容世界书、Galgame 视觉小说舞台、楼层剧情 CG、社区创意工坊 DLC、角色图鉴自定义模板、世界树 SL 与全能 AI 管家，并支持 **⚡ 多平台 API 直连** 与 **🌌 Antigravity（`agy` CLI）** 双引擎无损热切。

| 核心优势 | 具体表现 |
| :--- | :--- |
| **🪶 极致零依赖 · 极速冷启** | 纯 Python 标准库 + 原生 HTML/CSS/JS，无需 `pip install` / Node / Docker；Windows 裸机双击自动拉取便携 Python（SHA-256 校验），独占端口秒绑 + `ETag / 304` 校验实现极速冷启动 |
| **📖 Legado 书源 × 横屏双栏穿书** | `/m` 移动端与 APK 默认直达书架，兼容 **Legado 书源**（SSE 实时聚合搜书、`@js:` 批量求值百倍提速、`legado://` 深链直导）、对称细线页眉页脚与**横屏双栏**、安卓原生离线 TTS 听书与任意章原地穿书 |
| **🎨 创意工坊 × 自定义图鉴与分组** | 内置免登录社区 DLC 商店（多节点并发竞速 + 内容校验 + 离线缓存 + 一键更新/卸载 + 作者投稿联动打包）；支持**角色图鉴自定义模板**（西幻装备栏/修仙功法预设）与跨端同步的**全站自定义分组** |
| **💰 98%+ 真·Prefix Caching** | `system_prompt` 永久静态（动态导演准则严格后置 `<turn_context>`），长对话分块滑窗升级 `stride=16`，实测 DeepSeek / Claude / OpenAI / Gemini 热缓存命中率 **97.7%–98.5%**，舞台浮窗实时可见 |
| **🧠 长线防崩记忆 · 世界树防剧透** | 独立拆分的 3 个自动记忆开关、关键事实原地编辑与**批量管理**（无硬上限配额 + `0` 上限回溯保隔离区）；世界树 CoW 快照同步保存/恢复剧情摘要，彻底告别回溯剧透串线 |
| **🔒 100% 本地隐私 · 284 项单测** | 所有存档、密钥、书源、自定义模板与壁纸仅存本机；热更新覆盖前自动备份旧源码支持一键回滚，已删内置资产永不复活；Android 永久签名无损覆盖升级 + 生成期前台保活 |

```mermaid
flowchart LR
    A["本地小说 / Legado 书源 / 创意工坊 DLC"] --> B["/m 极简阅读器 (横屏双栏 · 原生听书)"]
    A --> C["完整跑团工作台 (ST 世界书 · 世界树 · 图鉴模板)"]
    B -- "任意章一键穿书" --> C
    C --> D["⚡ 多平台 API / 🌌 AGY CLI (98%+ Prefix Cache)"]
    D --> E["📜 卷轴剧场 / 🎮 Galgame 舞台 & 16:9 楼层 CG / 📖 精装电子书"]
```

---

## ✨ 视觉与核心玩法一览

<table>
  <tr>
    <td width="33.3%" valign="top">
      <img src="docs/images/feature_sprite_studio.jpg" alt="Galgame 舞台、楼层剧情 CG 与寻图工坊" width="100%" />
      <h4>🎮 Galgame 舞台 & 剧情 CG</h4>
      <p>剧场顶栏一键在「📜 小说卷轴」与「🎮 Galgame 舞台」无损互切；内置 11 源免 Key 寻图 + <b>Magius / Booru 标签寻图</b>与 WYSIWYG 抠图裁剪器，并打通外部生图 <b>16:9 楼层剧情 CG / 全屏事件 CG</b> 渲染、灯箱放大与重绘闭环。</p>
    </td>
    <td width="33.3%" valign="top">
      <img src="docs/images/feature_voice_ambiance.jpg" alt="三大语音库、原生离线听书、氛围粒子与桌宠" width="100%" />
      <h4>🎧 语音听书 · 氛围与 Q 版桌宠</h4>
      <p>内置 <b>Blue Archive（283 学生）+ 明日方舟 54 女 / 39 男干员</b>双配语音库，同时打通 <b>Android 11+ 系统原生离线 TTS</b> 与 Edge-TTS；搭配飘雪积雪脊、落樱、细雨、真实天气联动与可拖拽互动的 <b>Q 版桌宠</b>。</p>
    </td>
    <td width="33.3%" valign="top">
      <img src="docs/images/feature_world_codex.jpg" alt="Legado 书源阅读器、小说工坊、图谱与世界树" width="100%" />
      <h4>📚 书源阅读 · 图谱与世界树</h4>
      <p>兼容 <b>Legado 在线书源</b>与 <code>.epub/.docx/.md/.html/.txt</code>（最高 200 MB）极速直读；内置横竖屏对称双栏排版、可自定义装备栏的<b>角色图鉴</b>、三层关系图谱、防剧透世界树 SL 分支与精装 HTML 电子书导出。</p>
    </td>
  </tr>
</table>

---

## 🗺️ 两大入口 × 八大核心模块全景

| 模块 | 核心能力 |
| :--- | :--- |
| **📖 `/m` 极简阅读 & Legado 书源** | 移动端与 Android APK 默认直达书架（「我的书库 / 我的剧场 / 发现找书」三合一）；支持 **Legado 书源**（SSE 并发流式搜书/换源、`@js:` 批量求值提速、`legado://` 深链直导、离线预下载、净化规则、WebDAV 同步）、对称细线页眉页脚与**横屏双栏**、原生离线听书及任意章节原地穿书 |
| **🎮 Galgame 舞台 & 楼层剧情 CG** | 卷轴 / 视觉小说双态无损互切；随地点自动切背景与双人聚光灯、按引号拆页、11 源 + Magius 标签寻图与原图抠图裁剪；外部 ComfyUI / SD Forge 生成的 **16:9 楼层剧情 CG** 自动嵌入楼层卡片与 VN 全屏事件背景（多图切换 / 灯箱放大 / 重绘 / 安全删除） |
| **🎨 创意工坊 DLC & 全站自定义分组** | 免登录社区工坊商店（多节点并发竞速 + JSON/ZIP 魔数校验防假 200 + 本地目录离线缓存 + 已安装/可更新筛选 + 一键卸载不碰存档 + 拖拽本地 `.agypack.zip` 导入 + 作者一键联动打包）；支持玩家自由创建/管理**跨端同步的自定义资产分组** |
| **🧠 记忆工程 · 世界线 · 98%+ 缓存** | 3 个独立自动记忆开关（活存档 / 长期摘要 / 关键事实）、关键事实原地编辑 & **☑️ 批量管理**（无硬上限配额）、BM25 全历史召回、世界树 CoW 快照同步保存/恢复 `memory_summary` 防剧透；Layer 1/2 动态世界线覆写 + 可编辑/锁定人物回忆录；静态前缀 + `stride=16` 滑窗 + 舞台热缓存命中率实显 |
| **⚡ 极速直读 · 预蒸馏 · 四角色分工** | 拖入整本小说 **0-Token 秒开五件套** + 10% 超轻预蒸 + 实时单幕微蒸馏；后台静默预蒸馏（防剧透隔离区 + 双端状态胶囊 + 与换幕压缩/开场彻底解耦）；可选拆分 **导演 / 写手 / 低温异步提取 / 助手** 四角色多模型路由并分角色统计费用 |
| **🚀 新人 5 分钟入坑 & 零门槛开局** | 快捷预设明标 **「🆓 0 元免费试玩」/「💎 高性价比主力」** 并附官网直链；API Key 自动清洗 + `sk-` 纠错；高频报错全端中文诊断与快捷修复按钮；基础/高级设置折叠、侧栏分组、统一二步开局弹窗与一句话 AI 造剧本/角色卡 |
| **🌌 双引擎直连 · AI 管家 · ST 生态** | 兼容 OpenAI 协议（DeepSeek / GLM / 硅基流动 / OpenRouter / 中转）、Gemini、Claude、Ollama 与 **反重力 `agy` CLI 前端直连**；AI 管家本地聊天记录持久化 + 增量防清空改卡 + `.history` 滚动备份；完整兼容 ST V2/V3 PNG/JSON 卡、ERA/MVU 大卡净化、提示词透视镜全文展开与**角色图鉴自定义模板** |
| **🔒 全平台隐私底座 & 自动备份回滚** | Windows 绿色免装便携包 + **Android 原生离线 APK**（永久固定签名无损升级、生成期 `PARTIAL_WAKE_LOCK` + 前台通知保活、切回前台自动同步）+ 电脑一键**局域网手机伴侣**（6 位 PIN + 二维码）；热更新前自动备份旧源码支持一键还原，已删内置资产记录不复活 |

---

## 🆕 v0.8.3 新人体验 · 阅读排版 · 记忆稳态 · 楼层 CG 全面进化版

- **🎯 新人前 5 分钟丝滑入坑（双端全覆盖）**：
  - API Key 输入自动清理空格/换行并附 `sk-` 温和提示；向导快捷预设明确标出 **「🆓 0 元免费试玩」**（智谱/硅基流动）与 **「💎 高性价比主力 · 需充值」**（DeepSeek）及官网直达链接；发送前缺 Key 自动保草稿拦截。
  - 全端高频 API 报错「说人话」中文诊断层（覆盖 `HTTP 401/402/403/404/429`、`Errno 110` 超时、JSON 截断解析失败），并配一键重试 / 跳转配置按钮；设置页按「基础 / 高级」分层折叠、侧边栏微标题分组、非 CLI 用户首屏去噪、手机 `/m` 空书库/空剧场新增 **🔍 发现找书 + 🎭 原地开玩内置剧本** 快捷入口。
- **📖 阅读器横竖屏排版重构 & 安卓 `@js:` 书源百倍提速**：
  - 分页模式新增上下对称极细分割线页眉 `#readerPagerHead` 与页脚 `#readerPagerFoot`，修复首帧误扣 32px 宽度、横屏紧凑规则覆盖、安卓边到边双层底部留白以及点击正中间呼出菜单时的状态栏跳动重排，支持横屏沉浸满屏、可选挖孔避让与横屏双栏排版。
  - 新增 Legado 纯计算 `@js:` 目录批量求值（`eval_js_batch`），将「企鹅浏览」等大目录书源的千次桥接折叠为 1–3 次调用；放行 `legado://` / `yuedu://` 书源深链直导，修复 Android 11+ 系统原生离线 TTS 与双端兼容。
- **🧠 记忆系统精细化 & 底盘稳态 + 降冷缓存**：
  - 每幕结束自动触发拆分为 3 个独立开关（自动活存档 / 自动长期摘要 / 自动关键事实）；关键事实支持原地点击编辑、**☑️ 批量管理**（多选/单删保选/一次原子保存/透传 `id`）及无硬上限的保留/注入条数配置（`0` 时回溯隔离区不丢数据）。
  - 世界树 CoW 快照同步保存/恢复 `memory_summary`（彻底杜绝回溯剧透串线），`jumpTreeNode` / `forkTreeNode` / `checkoutTreeBranch` 补齐流式切换拦截；动态导演准则移至尾部 `<turn_context>`、滑窗步长升级为 `stride=16` 并展示热缓存命中率；Android 端新增生成期前台通知 + `PARTIAL_WAKE_LOCK` 保活（兼容 Android 13/14+ 权限与异常兜底）及切回前台自动同步。
- **🖼️ 外部生图「楼层剧情 CG」渲染闭环**：
  - `active_session` 自动序列化绑定楼层的 16:9 剧情 CG（`data/cg/index.json` 纳入 `ETag` 实时失效，删除接口严格校验会话隔离与 `AND` 精确匹配）；主舞台楼层卡片自动渲染 16:9 CG 封面、多图切换、全屏灯箱、重绘与删除，Galgame 视觉小说模式同步支持事件 CG 全屏展示、立绘互切与 Backlog 缩略图。

<details>
<summary><b>📦 展开查看 v0.8.0 – v0.8.2 更新记录（Legado 书源 / 创意工坊 DLC / 自定义图鉴与更新回滚）</b></summary>

- **v0.8.2**：记忆压缩与换幕蒸馏完全解耦（全局设置统一卡片 + 换幕弹窗独立开关）；Android 横屏沉浸满屏与可选挖孔避让；批量修复换幕第 3 步提交参数、防跳幕加锁、微蒸馏开关防漏写、分页挖孔宽度扣除与横屏底部导航栏避让。
- **v0.8.1**：热更新覆盖前自动备份旧源码到 `data/update_backups/` 支持一键还原；已删除内置资产记录 `data/deleted_builtins.json` 更新不复活；升级卷宗 AI 摘要与 BM25 全历史召回；人物回忆录可增删改并加防覆写锁；提示词透视镜支持展开全文；新增数据驱动**角色图鉴自定义模板**（西幻装备栏/修仙功法预设）；全面升级**创意工坊**（多节点并发竞速 + 内容校验 + 离线缓存 + 一键卸载/更新 + 作者投稿联动打包）及全站**自定义资产分组**、精装书导出优化。
- **v0.8.0**：`/m` 极简阅读器正式接入 **Legado 在线书源生态**（SSE 流式并发搜书/换源、发现页、目录缓存与离线预下载、净化规则、WebDAV 同步、阅读统计）；压缩旧剧情放宽至 1 楼前后端彻底闭环；AI 管家本地聊天记录持久化；空回复自动静默重试与诊断透传。

</details>

<details>
<summary><b>📦 展开查看 v0.7.5 更新记录（长线跑团防崩进化版：预蒸馏 / 动态世界线 / 四角色分工）</b></summary>

### 🆕 v0.7.5 长线跑团防崩进化版（含 v0.7.4 底座升级）

- **⚡ M1 后台预蒸馏（Pre-Distillation）+ 双端状态胶囊**：复用 `core/task_manager.py` 后台线程底座，在游玩第 $N$ 幕时静默预蒸馏后续幕（可配提前 `1~3` 幕、首蒸 `1~5` 幕、限流冷却 `10~300s`）写入独立隔离区 `pending_acts/act_<idx>.json`（严格 Spoiler Guard 防剧透，仅换幕时原子合并入活跃世界书）；支持唯一 `task_key` 去重与快切接管进度条、429 限流静默退避冷却，以及完整版与 `/m` 极简阅读器双端极简状态胶囊（`💤 预蒸已关 / ⏳ 预蒸中 / ⚡ 下幕已就绪 / ⚠️ 预蒸失败`）与点击即开轻设置弹窗。
- **🌌 M2 动态世界线演化 & 人物回忆录（Worldline Overlay & Memoirs）**：实现「Layer 1 只读基线层 + Layer 2 分支独立覆写层」两层世界书架构（支持 `suppress / override / append / add` 且死守静态前缀缓存命中），世界树建分支自动深拷贝隔离；换幕或每 $K$ 轮异步生成冲突 Diff 审核卡片（采纳 / 微调后采纳 / 忽略）与 20 份历史快照一键回滚；长记忆压缩淘汰的早年人物羁绊自动归档为 `memoirs[]` 关键词按需召回，支持跨存档 JSON 导出/导入。
- **🎭 M3 进阶四角色多 AI 分工路由**：默认折叠在模型设置「⚙️ 进阶多 AI 分工（可选）」，单 Key 开箱零配置兼容（导演默认关闭、提取与助手自动跟随写手）；进阶可拆分 **导演（节拍大纲） / 写手（纯正文剥离） / 低温异步提取（带 `generation_token` 四元组 Swipe 防串账锁 + 429 重试/回退 + 手动补提取） / 助手**，并按角色分别统计 Token 与费用。
- **📱 M4 极简剧本模式精修 & v0.7.4 架构底座**：剧场模式隐藏无效的「左右翻页」选项并强制竖排兜底（不覆盖纯小说翻页偏好）；路由按业务拆分为 `routes/{chat,lore,novel,backup,system}.py`；内置纯标准库 Edge-TTS 与断线重连 `task_id` 续拉底座；修复 DeepSeek 思考关闭参数、5 路 Prefix Cache 暗坑、群像图鉴全链路、长期记忆原地编辑、世界书内嵌查看编辑与多项 P0/P1 安全边界。

</details>

<details>
<summary><b>📦 展开查看 v0.7.3 更新记录（极简阅读器大升级与移动端热修）</b></summary>

### 🆕 v0.7.3 极简阅读器大升级与移动端热修

- **📖 `/m` 极简阅读器沉浸式阅读大升级（起点/刺猬猫风体验）**：三区点击 + 精简顶底栏 + 半屏目录 & 全文搜索；新增 `上下滚动 / 左右平移 / 左右覆盖 / 无动画` 四档翻页引擎与 `14px ~ 36px` 字号、护眼压暗遮罩、5 套主题单行快切；双轨悬浮听书条与自然中文多音色试听。
- **📱 修复旧版 Android WebView 弹窗偏移不可见（Chrome < 87）**：全面补齐 `top/right/bottom/left: 0` 兜底，解决旧机型模态窗偏移问题。
- **🚀 修复安卓更新弹窗死链 & 并发探活选路**：内置标准库 `ThreadPoolExecutor` 2 秒并发竞速探活，自动锁定最快可用下载线路。

</details>

<details>
<summary><b>📦 展开查看 v0.7.0 – v0.7.2 更新记录（极简阅读 <code>/m</code> / 反重力 CLI / 手机伴侣 / 创意工坊 / 桌宠）</b></summary>

- **v0.7.2**：剧本库 & 角色卡库统一「二步开局配置弹窗」（可视化单选主/备选/自定义开场白，自由搭配人设/文风/世界书芯片）；手机端小说工坊横向溢出与控件精修。
- **v0.7.1**：AI 管家增量合并与 `.history` 滚动备份；Gemini/DeepSeek 思考模型 `max_tokens` 保底；`/m` 书架与小说解析增强；新玩家模板去偏置与 LAN 安全边界加固。
- **v0.7.0**：新增 `/m` 极简书架与穿书剧场、反重力 `agy` CLI 前端直连、一键手机伴侣（6 位 PIN + 二维码）、社区创意工坊（Workshop）、全方向可折叠工作台、Q 版可拖拽桌宠、Magius 标签寻图与冷启动 4× 提速。

</details>

<details>
<summary><b>📦 展开查看 v0.6.0 更新记录（极速直读 & 边玩边蒸 / 一句话 AI 造卡 / ST 预设与正则 / 缓存透视镜）</b></summary>

- **⚡ 极速直读 & 边玩边蒸**：0-Token 秒开五件套、10% 超轻预蒸 + 90% 实时单幕微蒸馏、零剧透后期重戏人物雷达与长对话卷宗归档。
- **✨ 零门槛开局 & ST 生态**：一句话 AI 造剧本/角色卡并直开、可视化角色卡编辑器、Quick Replies 快捷胶囊、单轮临时导演指令、ST 预设 JSON 导入、纯文本正则渲染、上下文与缓存透视镜、一键全量数据备份/恢复。

</details>

<details>
<summary><b>📦 展开查看 v0.5.x 及 v0.4.x 基础能力清单（ERA/MVU 净化 / Android 固定签名 / 外部扩展 / 11 源寻图）</b></summary>

- **v0.5.1 / v0.5.0**：类脑 ERA/MVU 大卡原生净化与折叠、Android APK 永久固定签名无损覆盖升级、长 JSON 强容错自愈、AI 管家大卡工具集、可选外部扩展中心（ComfyUI / SD Forge / GPT-SoVITS / CosyVoice2）、文笔防复读参数与 Galgame 引号拆页。
- **v0.4.x 基础能力**：Galgame 视觉小说舞台、11 源免 Key 寻图引擎 + WYSIWYG 抠图裁剪器、BA（283 学生）+ 明日方舟（54 女 / 39 男干员）三语音库、GitHub 一键无损热更新、全格式小说零依赖解析、双轨时空与真实天气联动、5 套护眼主题 + 壁纸裁剪器、氛围粒子、世界线整合包 `.agypack.zip`、精装 HTML 电子书导出、完整 SillyTavern 世界书与 d100 检定。

</details>

---

## 🚀 快速开始

### 方式一：Windows 便携压缩包（推荐新手，免装 Python）
1. 前往 **[Releases](https://github.com/qq836629074/AGY-Tavern/releases/latest)** 下载最新版 `AGY-Tavern_v0.8.3_Windows.zip` 并解压到任意目录。
2. 双击 **`启动酒馆网页.bat`**（即使未装 Python 也会自动拉取便携版 Python 3.12.8 并完成 SHA-256 校验，系统自带 Python 也会自动补齐轻量依赖）；如需桌面入口可双击 **`生成桌面图标快捷方式.bat`**。
3. 浏览器自动打开 `http://127.0.0.1:8765`（手机风格阅读器在 `http://127.0.0.1:8765/m`），按 30 秒引导选择 **🆓 0 元免费试玩** 或 **DeepSeek / 中转站** 即可开玩！

> [!NOTE]
> **老版本无损升级**：关闭旧窗口后直接解压覆盖原目录，或点击网页左上角版本号 **`v0.8.3`** 使用**一键无损热更新**（自动备份旧源码支持回滚），所有存档、密钥、书架、书源与壁纸 100% 保留。  
> **启动超时排障**：请保持黑色控制台窗口不要关闭；如开启了 **UU 加速器 / 游戏加速器 / 全局代理**，请将 `127.0.0.1` 加入直连白名单并允许防火墙放行 Python。

### 方式二：Android 手机原生离线 APK / 局域网手机伴侣
- **Android 独立客户端**：前往 **[Releases](https://github.com/qq836629074/AGY-Tavern/releases/latest)** 下载 `AGY-Tavern_v0.8.3_Android.apk` 安装即玩（内置 Python 引擎，默认直达 `/m` 极简书架，支持 Legado 书源、横屏双栏、原生离线听书与生成期前台保活；**永久固定签名**直接覆盖升级不丢存档）。
- **电脑端一键手机伴侣**：在电脑网页控制台直接开启「📱 手机伴侣」（或双击 **`启动局域网手机版.bat`**），同 Wi-Fi 下手机扫码或输入 6 位 PIN 口令即可同步游玩与接力看书。

### 方式三：源码运行（需 Python 3.10+，零 `pip install`）
```bash
git clone https://github.com/qq836629074/AGY-Tavern.git
cd AGY-Tavern
python web_ui.py --open
```

---

## 🌌 Antigravity 协同 CLI
```bash
python tavern.py list
python tavern.py start --scenario <scenario_id> --conv <conv_id>
python tavern.py turn-prep --conv <conv_id> --user "你的行动或台词"
python tavern.py turn-commit --conv <conv_id> \
  --user "..." --brief "..." --mood "轻松" \
  -c "A. ..." -c "B. ..." -c "C. ..."
python tavern.py set-avatar --type <character|entity|persona> \
  --id <id> --file <image_path> [--session <sid>]
python tavern.py status --conv <conv_id>
```

---

## 🧪 运行单元测试
```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

---

## 📄 开源协议与说明
- 本项目代码基于 **[MIT License](LICENSE)** 开源，欢迎 Star ⭐、Fork 与二次开发。
- `data/` 目录中附带的示例剧本、角色卡与世界书仅作引擎功能演示与个人学习交流用途，相关原作版权归原作者及版权方所有，请勿用于任何商业用途；如有版权异议请联系移除。
