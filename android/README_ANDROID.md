# AGY-Tavern 安卓独立 APK 打包说明（Chaquopy + GitHub Actions）

无需在本地安装 Android Studio！只要把本目录 `android/` 和 `.github/workflows/build_android.yml` 提交到你的 GitHub 仓库：

1. 打开 GitHub 仓库 → **Actions** → 点击左侧 **Build Android APK (Chaquopy)** → 点右侧 **Run workflow**；
2. 等待约 5～8 分钟，在构建结果的 **Artifacts** 里下载 `AGY-Tavern-Android-APK` 解压即可直接安装到安卓手机；
3. 以后每次打 `v*` 标签发新版本（如 `v0.6.0`），GitHub Actions 会自动把最新 `core/`、`web/`、`web_ui.py` 打包成 APK 并附到 Release 页。

## 设计亮点
- **100% 复用现有纯 Python 零依赖后端**：零代码重写，所有功能与 PC 版完全同步。
- **升级不丢存档**：用户存档、API Key、角色卡、小说保存在安卓应用私有可写目录 `filesDir/agy_tavern_home/data/`，覆盖安装新 APK 绝不覆盖已有数据。
- **后台保活 + 完整文件导入**：通过 `TavernService` 前台服务防杀后台，`MainActivity` 已接通系统文件选择器（可直接导入角色卡/世界书/小说/图片）。
