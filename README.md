<div align="center">

<img src="web/app_icon.png" alt="AGY-Tavern Logo" width="84" />

# AGY-Tavern

**零依赖本地全功能 AI 酒馆 × Galgame 视觉小说导演工作台**

*纯 Python 3.10+ 标准库 + 原生 HTML/CSS/JS · 免安装开箱即玩 · 100% 隐私留存本机*

[![Version](https://img.shields.io/badge/Release-v0.4.2-7c5cff?style=for-the-badge)](https://github.com/qq836629074/AGY-Tavern/releases)
[![Python](https://img.shields.io/badge/Python-3.10%2B%20Stdlib%20Only-3776ab?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/Dependencies-Zero-00c896?style=for-the-badge)](#-为什么选择-agy-tavern)
[![Tests](https://img.shields.io/badge/Unit%20Tests-88%2F88%20Passing-2ea44f?style=for-the-badge)](#-运行单元测试)
[![License](https://img.shields.io/badge/License-MIT-f5a623?style=for-the-badge)](LICENSE)

[✨ 视觉特性](#-视觉与玩法一览) · [🆕 v0.4.0 更新](#-v040-重磅新特性) · [🚀 30秒开玩](#-快速开始) · [🌌 CLI 协同](#-antigravity-协同-cli) · [🧪 单元测试](#-运行单元测试)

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
| **🛡️ 81 项安全与回归单测** | 覆盖热更新白名单与符号链接拦截、图源代理 SSRF 防护（兼容 TUN/FakeIP）、Zip-Slip/Zip-Bomb 防御、多格式头像与世界线包完整回归 |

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

## 🆕 v0.4.0 重磅新特性

- **🎮 Galgame 视觉小说舞台模式**：顶栏一键切换「📜 卷轴 / 🎮 舞台」，共用同一份存档，兼容 API 直连与 Antigravity 0 费实时回溯；随 `state.location` 自动匹配场景并 0.8s 淡入转场，支持双人同台聚光灯、毛玻璃 ADV 逐段翻页框、居中选项与失效立绘一键自愈。
- **🖼️ 11 源免 Key 寻图引擎 + 所见即所得裁剪器**：内置 PRTS / 必应 / 百度 / B站 GameWiki / Bangumi / 萌娘百科 / Wallhaven / Safebooru 等 11 源（支持测速、自定义 JSON 图源、`换一批` 翻页、原创外貌检索与透明 PNG 优先）；配备**原图坐标系裁剪器**（缩放拖拽、容差滑块/吸管/保留擦除画笔、纯白纯色背景自动抠图），头像工坊支持直接从当前立绘裁头像。
- **🎧 剧场三语音库（BA + 明日方舟男女声）& 离线包**：开源直链按需播放 + 本地线程安全原子缓存；覆盖 **BA 女声（12 精选 + 一键同步 SchaleDB 283 学生）**、**明日方舟 54 女干员 & 39 男干员**（日/中配热切）；分层性别推断防错配，名字牌旁随时 `🎲 随机换声` / `⇄ 换男/女声`；内置轻量/标准/全量断点续传下载器并支持自备目录/ZIP 挂载。
- **🔄 GitHub 一键无损热更新**：顶栏与设置页内置版本检测与更新日志弹窗，国内镜像加速下载、官方仓库白名单 + 符号链接校验，严格跳过个人存档、API Key、`.env`、角色卡与壁纸。
- **📚 小说工坊全格式零依赖解析**：原生标准库直读 **`.epub`（自动提取封面绑卡）、`.docx`、`.md`、`.html`、`.txt`**（最高 200 MB 流式上传）。
- **🕰️ 双轨时空 · 节假日 · 真实天气联动**：默认「⏳ 剧情历法」防架空串戏，可选切「🌍 现实时空」感知 2025–2035 农历传统节日 / 二十四节气 / 玩家生日 / 阔别重逢，并免 Key 拉取真实天气自动联动雨/雪/星尘粒子。

<details>
<summary><b>📖 展开查看完整核心能力清单（主题壁纸 / API 直连 / AI 管家 / 世界书 / 电子书等）</b></summary>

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
1. 前往本仓库右侧 **[Releases](https://github.com/qq836629074/AGY-Tavern/releases)** 下载最新版 `AGY-Tavern_v0.4.2_Windows.zip` 并解压到任意文件夹。
2. 双击 **`启动酒馆网页.bat`**（即使电脑未安装 Python，也会自动从国内镜像下载约 10.6 MB 绿色便携版 Python 3.12.8 并完成 SHA-256 校验，免安装零污染）。
3. 浏览器自动打开 `http://127.0.0.1:8765`，按 30 秒新手引导在 **🔌 API 接入** 填入自己的 API Key 即可开玩！

> 💡 **老版本无损升级**：关闭旧版控制台窗口后，直接解压新包覆盖原目录（冲突点「全部替换」），或在网页左上角点击版本号直接**一键热更新**，所有存档、密钥、角色卡与壁纸均 100% 保留。

### 方式二：源码运行（需 Python 3.10+，零 `pip install`）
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
