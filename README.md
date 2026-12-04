# AGY-Tavern · 零依赖本地全功能 AI 酒馆引擎

**AGY-Tavern** 是一个**纯 Python 标准库 + 原生 HTML/CSS/JS**、零三方依赖的本地 SillyTavern 兼容 + 群像导演跑团工作台，支持 **⚡ API 直连满血前端** 与 **🌌 Antigravity 协同** 双引擎热切，所有存档、角色卡、世界书与 API 密钥均 **100% 留存在本机**。

## ✨ 核心特性（v0.3.2）

- **🎨 5 套内置主题 + 自定义背景壁纸与裁剪器**：一键切换「🌌 午夜星海 / 🌆 柔雾暮灰 / 📜 羊皮暖纸 / ☀️ 晴空晨白 / 🌿 青岚护眼」五套深浅护眼配色；支持上传 PNG / JPG / WebP / GIF（最高 25 MB）自定义全屏背景壁纸，上传时自动弹出**交互式背景裁剪器**（支持鼠标拖拽平移、滚轮/滑杆缩放、自动适配屏幕/16:9/21:9/4:3 比例与三分参考线，GIF 支持保留原图动效），搭配全局毛玻璃面板、**默认 0px 零模糊**与可实时微调的遮罩/模糊度滑杆。
- **⚡ API 直连满血剧场**：支持 OpenAI 兼容（DeepSeek / 智谱 GLM / OpenRouter / 各类中转）、Google Gemini 原生、Claude / Anthropic 原生与本地 Ollama / LM Studio；支持 SSE 逐字流式长文、推理模型思考过程折叠与思考强度热切、正文内嵌流式 A/B/C 选项、Swipe 多版本重生成、高燃手机/PRTS 群聊气泡与章节通关（Act Clear）庆典横幅。
- **🎨 万能角色头像工坊（双模式）**：支持为**角色卡、角色图鉴 NPC/伙伴/子嗣、玩家人设**上传/拖拽/粘贴本地头像（自动居中裁切 512×512），并内置**🌌 反重力内置生图（免 Key 一键复制 CLI 回填指令）**与**⚡ API 直连生图（SiliconFlow Kolors/FLUX / Gemini 原生生图 / OpenAI `gpt-image-1` / 中转站）**双模式。
- **✨ 酒馆全能 AI 管家**：右下角侧边操控台，支持上传图片、文档与 PNG 角色卡，用自然语言直接指挥 AI 写角色卡、建剧本、补世界书、加导演规则、批量调整角色好感、管理图鉴、操作世界树或一键蒸馏小说。
- **📦 世界线整合包 & 离线精装电子书导出**：支持 `.agypack.zip` 一键打包/预览/无冲突导入整套世界线（含 Zip-Slip/Zip-Bomb 防护）、导出 SillyTavern V2 PNG 角色卡，以及将当前分支导出为带目录、主题切换与离线内嵌头像的**单文件精装 HTML 电子书 / Markdown**。
- **🌌 三层星轨关系图谱**：在角色图鉴中以主角为核心自动生成三层星座关系图（含密集节点错位防贴边、聚光灯点击聚焦模式与高清 PNG 导出）。
- **🌦️ 剧场氛围粒子 & 语音朗读**：内置纯 Canvas 实时天气粒子（雨/雪/樱花/萤火/星尘）与分段 Web Speech API 语音播报。
- **📚 小说工坊一键蒸馏 + 原著章节贴合**：拖入任意 `.txt` 小说自动分章（原生二进制流式导入，**最高支持 200 MB** 超大网文并带千章级分页目录），支持用当前 API 一键生成「世界卡 + 世界书 + 分章主线剧本 + 主角人设」四件套（及后续章节增量追加），并可按当前幕动态抽选原著章节细节防 OOC。
- **📖 完整 SillyTavern 世界书引擎**：兼容 V2/V3 JSON & PNG 角色卡导入；支持 `Constant` / `Selective` / `Sticky` / `Cooldown` / `Delay` / 概率冻结 / 递归联动 / Token 预算裁剪；支持全局与单局独立切换「🛡️ 精准触发 · 防剧透」与「⚡ 全量静态预载 · 省流模式」。
- **🧭 世界观自适应 4 栏角色图鉴**：玩家栏 / 伙伴栏 / 子嗣栏 / 角色栏，支持 `-100~100` 正负好感与敌意条、经历按楼层正序排列、无损更名合并与 AI 自动退场清理。
- **🌳 可视化世界树 & SL 存档**：任意历史楼层一键跳跃、分叉平行世界线、删改子树、SL 读档同步回溯图鉴。
- **🎲 后台 d100 掷骰检定**：剧场顶部一键开关（默认关闭纯叙事）；支持四档客观难度（简单 30 / 常规 45 / 困难 60 / 极难 75）、自动读取玩家能力栏与自定义技能加值。
- **💰 真·Prompt Prefix Caching**：保持 `system_prompt` 纯静态，将动态状态、命中世界书（滑动窗口自动去重）与回捞记忆挂载在最新轮上下文，最大化 DeepSeek / Claude / OpenAI / Gemini 缓存命中率。
- **🎯 首次打开内置新手引导**：提供一次性交互式聚光灯导览，30 秒熟悉全部核心区域（随时可点左上角 `?` 重看）。

## 🚀 快速开始

### 方式一：直接下载便携压缩包（推荐 Windows 新手）
1. 前往本仓库右侧 **Releases** 下载最新 `.zip` 压缩包并解压到任意文件夹。
2. 双击 **`启动酒馆网页.bat`**（即使电脑未安装 Python，也会自动从国内镜像下载约 10.6 MB 绿色便携版 Python 3.12.8 并做 SHA-256 校验，免安装零污染）。
3. 浏览器自动打开 `http://127.0.0.1:8765`，按新手引导在 **🔌 API 接入** 填入自己的 API Key 即可开玩！

### 方式二：源码运行（需 Python 3.10+，零 `pip install`）
```bash
git clone https://github.com/qq836629074/AGY-Tavern.git
cd AGY-Tavern
python web_ui.py --open
```
> Windows 也可直接双击 `launch_web.bat` 或 `启动酒馆网页.bat`。所有个人配置与存档默认写入被 `.gitignore` 忽略的 `data/api_config.json`、`data/config.json` 与 `data/sessions/`，后续 `git pull` 更新代码不会覆盖个人数据。

## 🌌 常用 CLI 命令（Antigravity 协同模式）
```bash
python tavern.py list
python tavern.py start --scenario <scenario_id> --conv <conv_id>
python tavern.py turn-prep --conv <conv_id> --user "你的行动或台词"
python tavern.py turn-commit --conv <conv_id> --user "..." --brief "..." --mood "轻松" -c "A. ..." -c "B. ..." -c "C. ..."
python tavern.py set-avatar --type <character|entity|persona> --id <id> --file <image_path> [--session <sid>]
python tavern.py status --conv <conv_id>
```

## 🧪 运行单元测试
```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

## 📄 开源协议与说明
- 本项目代码基于 **MIT License** 开源，欢迎 Star、Fork 与二次开发。
- `data/` 目录中附带的示例剧本、角色卡与世界书仅作引擎功能演示与个人学习交流用途，相关原作版权归原作者及版权方所有，请勿用于任何商业用途；如有版权异议请联系移除。
