<div align="center">

<img src="web/app_icon.png" alt="AGY-Tavern Logo" width="84" />

# AGY-Tavern

**零依赖本地全功能 AI 酒馆 × Galgame 视觉小说导演工作台**

*纯 Python 3.10+ 标准库 + 原生 HTML/CSS/JS · 免安装开箱即玩 · 100% 隐私留存本机*

[![Version](https://img.shields.io/badge/Release-v0.7.2-7c5cff?style=for-the-badge)](https://github.com/qq836629074/AGY-Tavern/releases)
[![Android](https://img.shields.io/badge/Android-APK%20Ready-3ddc84?style=for-the-badge&logo=android&logoColor=white)](https://github.com/qq836629074/AGY-Tavern/releases)
[![Python](https://img.shields.io/badge/Python-3.10%2B%20Stdlib%20Only-3776ab?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/Dependencies-Zero-00c896?style=for-the-badge)](#-为什么选择-agy-tavern)
[![Tests](https://img.shields.io/badge/Unit%20Tests-169%2F169%20Passing-2ea44f?style=for-the-badge)](#-运行单元测试)
[![License](https://img.shields.io/badge/License-MIT-f5a623?style=for-the-badge)](LICENSE)

[✨ 视觉特性](#-视觉与玩法一览) · [🆕 v0.7.2 更新](#-v072-二步开局配置与移动端精修) · [🚀 30秒开玩](#-快速开始) · [🌌 CLI 协同](#-antigravity-协同-cli) · [🧪 单元测试](#-运行单元测试)

<br />

<img src="docs/images/hero_stage.jpg" alt="AGY-Tavern Galgame 舞台与星夜剧场主视觉" width="100%" />

</div>

---

## 💡 为什么选择 AGY-Tavern？

**AGY-Tavern** 将 **SillyTavern 兼容世界书引擎**、**群像导演跑团工作台** 与 **可一键切换的 Galgame 视觉小说舞台** 融为一体，支持 **⚡ API 直连满血前端** 与 **🌌 Antigravity 协同** 双引擎无损热切。

| 核心优势 | 具体表现 |
| :--- | :--- |
| **🪶 极致零依赖** | 纯 Python 标准库 + 原生前端，无需 `pip install` / Node / Docker；Windows 裸机双击 `.bat` 自动拉取绿色便携 Python（SHA-256 校验） |
| **💰 真·Prefix Caching** | `system_prompt` 永久静态，动态状态 / 世界书 / 记忆严格尾部挂载，实测 DeepSeek / Claude / OpenAI / Gemini 缓存命中率 **97.7%–98.1%** |
| **🔒 100% 本地隐私** | 所有存档、角色卡、世界书、头像壁纸与 API Key 均留在本地，GitHub 一键热更新严格跳过用户数据零覆盖 |
| **🛡️ 169 项安全与回归单测** | 覆盖热更新白名单与符号链接拦截、图源代理 SSRF 防护（兼容 TUN/FakeIP）、Zip-Slip/Zip-Bomb 防御、ERA/MVU 大卡净化、极速直读与微蒸馏、极简阅读器 `/m` 与穿书闭环、CLI 直连与 LAN 伴侣防爆破、前缀缓存不变性与全量备份恢复 |
| **📱 全平台多端畅玩** | Windows 绿色免装版 + **Android 原生离线 APK**（内置 Python 引擎，永久固定签名无损覆盖升级 + 客户端自动识别 APK 更新通道 + 手机端专属大白话引导）+ 局域网 6 位 PIN 手机直连 |

---

## ✨ 视觉与玩法一览

<table>
  <tr>
    <td width="33.3%" valign="top">
      <img src="docs/images/feature_sprite_studio.jpg" alt="Galgame 舞台与多源免 Key 寻图裁剪工坊" width="100%" />
      <h4>🎮 Galgame 舞台 & 11 源免 Key 寻图工坊</h4>
      <p>剧场顶栏一键在「📜 小说卷轴」与「🎮 Galgame 舞台」无损互切；内置 11 个免 Key 搜图源与原图坐标系 WYSIWYG 裁剪抠图器，纯白/纯色底自动识别抠除，按地点自动切换场景背景与双人聚光灯。</p>
    </td>
    <td width="33.3%" valign="top">
      <img src="docs/images/feature_voice_ambiance.jpg" alt="三大语音库与极简氛围粒子" width="100%" />
      <h4>🎧 三大角色语音库 & 极简氛围粒子</h4>
      <p>内置 <b>Blue Archive（283 学生）+ 明日方舟 54 女 / 39 男干员</b>（日配/中配一键切），智能性别配声 + 一键随机换声 + 离线分档下载；搭配输入框积雪脊飘雪、落樱、细雨涟漪与真实天气联动。</p>
    </td>
    <td width="33.3%" valign="top">
      <img src="docs/images/feature_world_codex.jpg" alt="全格式小说蒸馏与星轨关系图谱" width="100%" />
      <h4>📚 全格式小说工坊 · 星轨图谱 · 世界树</h4>
      <p>零依赖解析 <code>.epub/.docx/.md/.html/.txt</code>（最高 200 MB）一键蒸馏四件套与按幕防 OOC；内置三层星座关系图谱、可视化平行世界树 SL 读档、<code>.agypack.zip</code> 世界线包与离线精装 HTML 电子书导出。</p>
    </td>
  </tr>
</table>

---

## 🆕 v0.7.2 二步开局配置与移动端精修

- **🚀 剧本库 & 角色卡库统一「二步开局配置弹窗」**：点击「▶ 开始主线」或「▶ 开局」不再一把梭强吃默认绑定，开局前可可视化单选**剧本/分幕默认开场、驱动角色卡的全部主/备选开场白或手写自定义开场白**（支持一键存为备用开场），并自由搭配玩家人设、文风预设、多选世界书芯片（支持全不选）、初始时空、舞台模式、d100 掷骰与同台群聊配角。
- **📱 手机端布局细节精修**：`<=960px` 隐藏快捷胶囊自定义齿轮按钮保持界面清爽；修复小说工坊手机端横向溢出（双列折单列、选卷区间自适应两行、已蒸馏标签与底部长按钮自动换行、`.codex-card` 防撑破）及非剧场页签自动隐藏「收起顶栏」浮标避免遮挡顶部按钮。

<details>
<summary><b>📦 展开查看 v0.7.1 稳定性与安全精修（增量备份保护 / 思考令牌保底 / 极简书架修复 / 去偏置）</b></summary>

## 🆕 v0.7.1 稳定性与体验精修

- **🛡️ 防误清空保护与思考模型保底**：AI 管家 `save_character` / `save_lorebook` 改为增量合并（保留未传字段）并自动滚动备份至 `data/.history/`（最近 10 份）；自动长期摘要 `max_tokens` 提至 4096、`timeout` 放宽至 75s 并新增截断容错恢复；Gemini 思考模式自动扩容 `maxOutputTokens`（最高 20480），OpenAI 兼容原生思考模型（`reasoner`/`r1`/`qwq`/`glm-5.3`）默认保底 16384。
- **📖 `/m` 书架与小说链路完善**：修复书架章节数显示为 0 与穿书弹窗预填旧人设，恢复 `lan_restricted` 下的输入草稿，前后端双重同源校验杜绝 API Key 跨域名泄漏；重复穿书自动保留已有微蒸馏词条，支持 BOM/无 BOM UTF-16、`〇` 章节正则与长 EPUB 二次切章。
- **🌍 新玩家零污染 & 老功能/安全收口**：收紧罗德岛博士模板并移除 `ak_amiya` 硬兜底，`default_user` 与蒸馏/快生/骰子/通讯卡全面去偏置；修复世界书 `affection.<NPC>` 条件、`normalize_lorebook` 保留 `state_condition`、流式生成防串写与分支提交锁定、自定义侧栏切 Galgame、LAN 宿主机高危接口 403 边界、参考音频魔数校验、语音包下载 SSRF 防护与 `AgyCliManager` 并发写盘锁。

</details>

<details>
<summary><b>📦 展开查看 v0.7.0 重磅新特性（极简阅读 `/m` / 反重力 CLI 直连 / 手机伴侣 / 创意工坊 / Q 版桌宠 / 4× 提速）</b></summary>

## 🆕 v0.7.0 重磅新特性

### 📖 极简阅读与互动剧场（`/m`）· 手机与 APK 默认书架
- **📚 统一书架 × 沉浸双态阅读器**：新增零构建独立页面 `/m`（移动端与 Android APK 默认直达书架，完整控制台侧栏亦提供醒目入口）。「我的剧场」与「我的书库」双 Tab 封面卡片墙，支持上传或**直接调用内置搜图引擎**配封面、重命名/删除并同步小说工坊；跨电脑与手机自动云同步章节阅读进度。
- **✨ 读到哪章、从哪章一键穿书**：看原著小说翻到任意章节，点击「✨ 从本章穿书开团」即可原地建档并无缝切入互动跑团流式阅读；支持纯文字「摸鱼模式」、5 套主题同步、字号/行距/字体微调与极简引导。
- **🔌 极简书架直连 AI 抽屉**：无需跳离极简模式，右上角「🔌 接 AI」即可一键切换 API 直连 / 反重力直连、填 Key 选模型并测速保存，复杂参数亦可一键直达控制台 API 配置页。

### 🌌 反重力 CLI 直连跑团 · 手机伴侣模式 · 创意工坊
- **⚡ 反重力（`agy` CLI）前端直连**：网页剧场与 AI 管家现已原生接入官方 `agy` CLI，支持自由选择模型与思考强度、自动续接对话线程、SSE 实时流式输出与图片附件传参；局域网默认锁死本机权限防越权。
- **📱 一键手机伴侣模式**：电脑控制台直接开启/关闭局域网伴侣（自动展示 6 位随机 PIN、二维码、PIN 一键轮换立即失效旧会话，并内置登录防爆破锁定）。
- **🧩 社区创意工坊（Workshop）**：内置免登录浏览、搜索与一键安装社区共享的角色卡、剧本与世界线整合包；前端封面走酒馆后端镜像代理缓存，告别直连 GitHub 超时黑屏。

### 🎨 全方向收折交互 · Q 版可拖拽桌宠 · 4× 极速启动
- **↔️ 全方向可折叠工作台 & 移动端实机精修**：电脑端左右侧栏、顶栏、底栏输入区全面支持边缘拉手自由收折；手机端升级 `100dvh` + `safe-area-inset-bottom` 彻底告别底部浏览器工具栏遮挡，世界书触发标签自动折叠为单行汇总芯片，全屏宽度 AI 管家抽屉无露缝。
- **🐱 灵动 Q 版可拖拽桌宠 & Magius 标签寻图**：全新可拖拽、可连点互动发声/冒气泡、可自定义外观与音效的 Q 版 Gemini 娘桌宠（手机端默认隐藏防遮挡，可随时唤出）；寻图工坊新增 **Magius / Booru 标签寻图工作台**，5 套主题（含浅色日间模式）全面统一对比度与圆角规范。
- **🚀 冷启动与首屏 4× 提速**：重构 Windows 独占端口秒绑、加速大型对话转录日志增量索引与非阻塞 CLI 状态探测、修复 `_send_bytes` 重复 `no-store` 并启用版本化静态资源 `ETag / 304` 强缓存；同时恢复 **`生成桌面图标快捷方式.bat`** 并优化 `启动局域网手机版.bat` 便携 Python 自动探测。

</details>

<details>
<summary><b>📦 展开查看 v0.6.0 更新记录（极速直读 & 边玩边蒸 / 一句话 AI 造卡 / ST 预设与正则 / 上下文缓存透视镜）</b></summary>

### 🆕 v0.6.0 重磅新特性

### ⚡ 极速直读 & 边玩边蒸（10% 超轻预蒸 + 90% 实时微蒸馏）
- **🚀 0-Token 秒开五件套 & 10% 超轻预蒸**：拖入整本小说即可免漫长等待秒速切幕，自动生成完整五件套（导演世界卡 + 防 OOC 总纲世界书 + 分幕剧本 + 专属主角人设 + 原著语感文风预设），同时支持 API 10% 超轻预蒸与反重力 10% 指令一键复制。
- **✨ 边玩边蒸单幕微蒸馏 + 零剧透伏笔雷达**：进入新幕自动按当前玩家蝴蝶效应提炼本幕关键节拍并增量沉淀世界书（持久化供多周目与 `.agypack.zip` 复用），搭配纯本地零剧透「🔭 后期重戏人物雷达」与换幕自动卸载旧原文、沉淀活摘要。
- **📚 长对话卷宗归档**：几百楼长档一键将早期楼层浓缩沉淀进「📜 活存档回忆录」世界书词条，原楼层 100% 完整保留不删除。

### ✨ 零门槛开局 & 自由编辑闭环
- **💬 一句话 AI 造知名 IP 剧本 / 角色卡并直接开局**：剧本库与角色卡库顶部新增一句话创作栏（附热门 IP/角色快捷标签），单次调用快速生成完整分幕剧本或含 3 条不同情境开场白的角色卡，支持生成后立刻进戏，API 与反重力双模式通吃。
- **✏️ 全功能可视化角色卡编辑器 & 多开场白视觉预览器**：支持在线新建/自由编辑角色卡全部字段与多条备选开场白，无损保留卡内嵌世界书与扩展字段；卡片支持一键预览全部开场白并挑选开局。

### 🛠️ 高口碑 ST 功能原生吸收 & Gemini 稳定性增强
- **⚡ Quick Replies 快捷指令胶囊 + 🎯 本轮临时导演指令（用完即焚）**：输入框上方提供可自定义的快捷短语胶囊；工具栏新增单轮临时导演指令，仅注入当前轮动态尾部、发完自动清空，100% 不污染前缀缓存。
- **📥 ST 预设 JSON 导入 + 纯文本正则渲染 + 🔍 上下文与缓存透视镜**：支持一键导入 SillyTavern 对话预设 JSON（自动清洗 EJS/脚本、提取采样参数与安全纯文本显示正则）；点击缓存徽章即可只读透视各区块 Token 分布、命中率与触发词条。
- **🛡️ Gemini 五类安全放行 & 精准空回复诊断**：自动注入 `BLOCK_NONE` 安全策略并解析 `promptFeedback` / `finishReason`（SAFETY / RECITATION / MAX_TOKENS），彻底告别静默空楼层。

### 📱 手机端真机修复 & 全新大白话新手引导 & 舒适度甜点
- **📱 手机端三项真机体验修复**：抬升所有模态框/裁剪框层级并开窗/选图自动收起左右抽屉、Android 客户端更新自动引导下载最新固定签名 APK 覆盖安装、小屏全面防横向溢出兜底。
- **🧭 全新大白话双端新手教程**：剔除晦涩技术术语，30 秒 5 步上手，手机端自动切换触摸友好居中卡片与 `☰`/`🧭` 抽屉高亮指引。
- **📖 阅读字号调节 & 💾 一键全量数据备份/恢复**：支持 4 档护眼阅读字号随时切换；设置页支持一键打包备份全部存档、自建卡、世界书与壁纸（默认排除 API 密钥防误泄）并安全校验恢复。

</details>

<details>
<summary><b>📦 展开查看 v0.5.0 & v0.5.1 更新记录（ERA/MVU 大卡净化 / Android 固定签名 / AI 管家大卡工具 / 外部扩展中心）</b></summary>

### ⚡ v0.5.1 稳定性与大卡生态升级
- **🧹 类脑 ERA / MVU / TavernHelper 大卡原生净化与折叠**：导入重型变量卡时自动剥离开场白与备选开场白里的 `<VariableInsert>` / `<VariableEdit>` / `<UpdateVariable>` / `<era_data>` / `<script>` / `<style>` 脚本块并解包 `<content>`，自动暂停内嵌世界书中的常驻「强制变量更新规则」词条避免白烧 Token；剧场渲染层对任何残留变量块自动折叠为清爽的 `⚙️ 变量脚本` 折叠卡，并弹出净化统计与 AI 助手转原生状态栏引导。
- **🔐 Android APK 永久固定签名 & 无损覆盖更新**：接入长期固定发布证书 + `versionCode` 自动递增 + `versionName` 自动同步 Release Tag，从 v0.5.1 起安卓端直接覆盖安装升级、**100% 保留本地存档**。
- **🩺 小说蒸馏长 JSON 强容错自愈**：升级 `_loads_tolerant_json()`（`strict=False` + 字符串内未转义英文双引号/裸换行状态机修复 + 字符串外漏逗号/尾逗号自动补修 + 提示词对白引号规范），彻底根治长中文蒸馏偶发的 `Expecting ',' delimiter`。
- **🛟 启动黑框超时防呆排障**：Windows 启动控制台内置 UU 加速器 / 全局代理 / 防火墙排障指引，避免新手被代理劫持 `127.0.0.1` 卡死。

### 🚀 v0.5.0 五大核心板块 & 移动端体验
- **📱 Android 原生 APK & 局域网手机版 + 移动端全适配**：新增独立 Android 离线客户端（Chaquopy 内置 Python 引擎）与 `启动局域网手机版.bat`（6 位 PIN 保护）；手机端全面适配侧滑左右抽屉、可横向滚动顶栏/Galgame HUD，以及安卓 JSBridge / Web 全屏横屏自适应与返回键退出全屏。
- **🤖 AI 管家大卡神器**：新增 `grep_assets`（正则/关键词秒搜大卡与世界书）、`extract_asset_image_urls`（挖出卡内立绘/背景 URL）、`apply_media_from_url`（直接配立绘）与 `inspect_card_internals`（拆解内嵌世界书与高级变量区块，一键转为原生自定义右侧栏）。
- **📖 世界书与大卡管理升级**：世界书列表默认折叠（显示已启/总数）、一键全开全关、词条搜索、多本世界书重名/关键词冲突检测，支持将角色卡内嵌 `character_book` 一键拆出独立管理与 `state_condition` 状态触发。
- **✏️ 剧本库 & 世界树编辑闭环**：补全剧本卡片「查看/编辑」弹窗（各幕增删改与导演规则）；世界树节点预览卡支持直接编辑标题、正文与分支重命名/删除。
- **✍️ 文笔防复读 + Galgame 引号拆页**：开放 `min_p` / `frequency_penalty` / `presence_penalty`（兼容 KoboldCpp，自动适配 DeepSeek）、小说蒸馏自动摘录原著原话进 `mes_example`、Galgame ADV 台词框按引号将旁白与角色对白智能拆页。
- **🧩 可选外部引擎扩展中心（默认关闭，随插随用）**：内置 **ComfyUI (:8188) / SD Forge (:7860)** 工作流插座（自动拉模型、自定义 JSON、6 表情透明底立绘批量锻造、16:9 剧情 CG、去背景）与 **GPT-SoVITS (:9880) / SiliconFlow CosyVoice2 / 自定义 HTTP TTS** 语音插座（可复用内置 BA/方舟 5 秒原声参考，仅念引号内角色台词）。

</details>

<details>
<summary><b>📖 展开查看 v0.4.x 及完整基础能力清单（Galgame 舞台 / 11 源寻图 / 三大语音库 / 主题壁纸 / 电子书等）</b></summary>

- **🎮 Galgame 视觉小说舞台模式**：顶栏一键切换「📜 卷轴 / 🎮 舞台」，共用同一份存档，兼容 API 直连与 Antigravity 0 费实时回溯；随 `state.location` 自动匹配场景并 0.8s 淡入转场，支持双人同台聚光灯、毛玻璃 ADV 逐段翻页框、居中选项与失效立绘一键自愈。
- **🖼️ 11 源免 Key 寻图引擎 + 所见即所得裁剪器**：内置 PRTS / 必应 / 百度 / B站 GameWiki / Bangumi / 萌娘百科 / Wallhaven / Safebooru 等 11 源（支持测速、自定义 JSON 图源、`换一批` 翻页、原创外貌检索与透明 PNG 优先）；配备**原图坐标系裁剪器**（缩放拖拽、容差滑块/吸管/保留擦除画笔、纯白纯色背景自动抠图），头像工坊支持直接从当前立绘裁头像。
- **🎧 剧场三语音库（BA + 明日方舟男女声）& 离线包**：开源直链按需播放 + 本地线程安全原子缓存；覆盖 **BA 女声（12 精选 + 一键同步 SchaleDB 283 学生）**、**明日方舟 54 女干员 & 39 男干员**（日/中配热切）；分层性别推断防错配，名字牌旁随时 `🎲 随机换声` / `⇄ 换男/女声`；内置轻量/标准/全量断点续传下载器并支持自备目录/ZIP 挂载。
- **🔄 GitHub 一键无损热更新**：顶栏与设置页内置版本检测与更新日志弹窗，国内镜像加速下载、官方仓库白名单 + 符号链接校验，严格跳过个人存档、API Key、`.env`、角色卡与壁纸。
- **📚 小说工坊全格式零依赖解析**：原生标准库直读 **`.epub`（自动提取封面绑卡）、`.docx`、`.md`、`.html`、`.txt`**（最高 200 MB 流式上传）。
- **🕰️ 双轨时空 · 节假日 · 真实天气联动**：默认「⏳ 剧情历法」防架空串戏，可选切「🌍 现实时空」感知 2025–2035 农历传统节日 / 二十四节气 / 玩家生日 / 阔别重逢，并免 Key 拉取真实天气自动联动雨/雪/星尘粒子。

- **🎨 5 套内置护眼主题 + 自定义背景壁纸与裁剪器**：一键热切「🌌 午夜星海 / 🌆 柔雾暮灰 / 📜 羊皮暖纸 / ☀️ 晴空晨白 / 🌿 青岚护眼」；支持上传 PNG / JPG / WebP / GIF（最高 25 MB）自定义全屏壁纸与三分线交互裁剪器，默认 `0px` 零模糊毛玻璃层次。
- **❄️ 极简反重力氛围粒子 & TTS 设置**：单模式飘雪在输入框顶缘自然堆积雪脊、落樱轻落、细雨涟漪；设置页支持 Web Speech API 音色/语速调节与一键试听。
- **⚡ API 直连满血剧场**：支持 OpenAI 兼容（DeepSeek / 智谱 GLM / OpenRouter / 中转站）、Google Gemini 原生、Claude / Anthropic 原生与本地 Ollama / LM Studio；支持 SSE 流式长文、思考过程折叠与推理强度热切、流式内嵌 A/B/C 选项、Swipe 重生成、手机/PRTS 群聊气泡与章节通关庆典横幅。
- **🎨 万能角色头像工坊（双模式）**：支持为角色卡、图鉴 NPC/伙伴/子嗣、玩家人设上传/拖拽/粘贴/从立绘裁剪头像，并内置「🌌 反重力内置生图」与「⚡ API 直连生图（Kolors/FLUX / Gemini / OpenAI）」。
- **✨ 酒馆全能 AI 管家**：侧边操控台支持上传图片、文档与 PNG 角色卡，用自然语言直接建角色卡、写剧本、补世界书、管好感与图鉴、操作世界树或蒸馏小说。
- **📦 世界线整合包 & 离线精装电子书**：`.agypack.zip` 一键打包/预览/无冲突导入（支持多格式头像与安全校验）、导出 SillyTavern V2 PNG 角色卡、导出带目录与主题切换的单文件精装 HTML 电子书 / Markdown。
- **📖 完整 SillyTavern 世界书 & 四栏图鉴 & d100 检定**：兼容 V2/V3 JSON & PNG 角色卡；支持 `Constant/Selective/Sticky/Cooldown/Delay`、递归联动与 Token 预算裁剪；世界观自适应 4 栏图鉴（`-100~100` 好感/敌意条、经历正序追踪）；可选后台 d100 掷骰检定；首次打开内置 30 秒交互式聚光灯新手引导。

</details>

---

## 🚀 快速开始

### 方式一：下载 Windows 便携压缩包（推荐新手，免装 Python）
1. 前往本仓库右侧 **[Releases](https://github.com/qq836629074/AGY-Tavern/releases)** 下载最新版 `AGY-Tavern_v0.7.2_Windows.zip` 并解压到任意文件夹。
2. 双击 **`启动酒馆网页.bat`**（即使电脑未安装 Python，也会自动从国内镜像下载约 10.6 MB 绿色便携版 Python 3.12.8 并完成 SHA-256 校验，免安装零污染）；如需固定到桌面，可双击 **`生成桌面图标快捷方式.bat`** 一键在桌面创建带图标的 `AGY-Tavern` 快捷方式。
3. 浏览器自动打开 `http://127.0.0.1:8765`，按 30 秒新手引导在 **🔌 API 接入** 填入自己的 API Key 即可开玩！

> 💡 **老版本无损升级**：关闭旧版控制台窗口后，直接解压新包覆盖原目录（冲突点「全部替换」），或在网页左上角点击版本号直接**一键热更新**，所有存档、密钥、角色卡与壁纸均 100% 保留。
> 🛟 **启动打不开/超时排障**：请保持黑色控制台窗口不要关闭；如开启了 **UU 加速器 / 游戏加速器 / 全局代理**，请暂时关闭或将 `127.0.0.1` 加入直连白名单，并允许系统防火墙放行 Python。

### 方式二：Android 手机原生 APK / 局域网手机版
- **Android 独立客户端**：前往 **[Releases](https://github.com/qq836629074/AGY-Tavern/releases)** 直接下载 `AGY-Tavern_v0.7.2_Android.apk` 安装即玩（内置 Python 引擎，无需电脑，支持全屏横屏 Galgame 模式；永久固定签名直接覆盖升级不丢存档）。
- **电脑端局域网手机访问**：在电脑端双击 **`启动局域网手机版.bat`**，用同一 Wi-Fi 下的手机浏览器访问控制台打印的局域网地址并输入 6 位 PIN 口令即可畅玩。

### 方式三：源码运行（需 Python 3.10+，零 `pip install`）
```bash
git clone https://github.com/qq836629074/AGY-Tavern.git
cd AGY-Tavern
python web_ui.py --open
```
> Windows 也可直接双击 `launch_web.bat` 或 `启动酒馆网页.bat`。个人配置与存档默认写入被 `.gitignore` 忽略的路径，后续 `git pull` 更新代码不会覆盖个人数据。

---

## 🌌 Antigravity 协同 CLI
```bash
python tavern.py list
python tavern.py start --scenario <scenario_id> --conv <conv_id>
python tavern.py turn-prep --conv <conv_id> --user "你的行动或台词"
python tavern.py turn-commit --conv <conv_id> --user "..." --brief "..." --mood "轻松" -c "A. ..." -c "B. ..." -c "C. ..."
python tavern.py set-avatar --type <character|entity|persona> --id <id> --file <image_path> [--session <sid>]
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
