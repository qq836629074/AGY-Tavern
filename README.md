# AGY-Tavern · 零依赖本地全功能 AI 酒馆引擎

**AGY-Tavern** 是一个**纯 Python 标准库 + 原生 HTML/CSS/JS**、零三方依赖的本地 SillyTavern 兼容 + 群像导演跑团工作台，支持 **⚡ API 直连满血前端** 与 **🌌 Antigravity 协同** 双引擎热切，所有存档、角色卡、世界书与 API 密钥均 **100% 留存在本机**。

## ✨ 核心特性

- **⚡ API 直连满血剧场**：支持 OpenAI 兼容（DeepSeek / 智谱 GLM / OpenRouter / 各类中转）、Google Gemini 原生、Claude / Anthropic 原生与本地 Ollama / LM Studio；支持 SSE 逐字流式长文、推理模型思考过程折叠与思考强度热切、正文内嵌流式 A/B/C 选项、Swipe 多版本重生成与状态自动同步。
- **✨ 酒馆全能 AI 管家**：右下角侧边操控台，用自然语言直接指挥 AI 写角色卡、建剧本、补世界书、加导演规则、批量调整角色好感、管理图鉴、操作世界树或一键蒸馏小说。
- **📚 小说工坊一键蒸馏 + 原著章节贴合**：拖入任意 `.txt` 小说自动分章，支持用当前 API 一键生成「世界卡 + 世界书 + 分章主线剧本 + 主角人设」四件套（及后续章节增量追加），并可按当前幕动态抽选原著章节细节防 OOC。
- **📖 完整 SillyTavern 世界书引擎**：兼容 V2/V3 JSON & PNG 角色卡导入；支持 `Constant` / `Selective` / `Sticky` / `Cooldown` / `Delay` / 概率冻结 / 递归联动 / Token 预算裁剪。
- **🧭 世界观自适应 4 栏角色图鉴**：玩家栏 / 伙伴栏 / 子嗣栏 / 角色栏，支持 `-100~100` 正负好感与敌意条、经历按楼层正序排列、无损更名合并与 AI 自动退场清理。
- **🌳 可视化世界树 & SL 存档**：任意历史楼层一键跳跃、分叉平行世界线、删改子树、SL 读档同步回溯图鉴。
- **🎲 后台 d100 掷骰检定**：剧场顶部一键开关（默认关闭纯叙事）；支持四档客观难度（简单 30 / 常规 45 / 困难 60 / 极难 75）、自动读取玩家能力栏与自定义技能加值。
- **💰 真·Prompt Prefix Caching**：保持 `system_prompt` 纯静态，将动态状态、命中世界书与回捞记忆挂载在最新轮上下文，最大化 DeepSeek / Claude / OpenAI / Gemini 缓存命中率。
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
python tavern.py status --conv <conv_id>
```

## 🧪 运行单元测试
```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

## 📄 开源协议与说明
- 本项目代码基于 **MIT License** 开源，欢迎 Star、Fork 与二次开发。
- `data/` 目录中附带的示例剧本、角色卡与世界书仅作引擎功能演示与个人学习交流用途，相关原作版权归原作者及版权方所有，请勿用于任何商业用途；如有版权异议请联系移除。
