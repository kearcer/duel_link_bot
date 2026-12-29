# Duel Links Android Suite（安卓免 Root 双独立 App 工程）

本目录为基于 Kotlin + Jetpack Compose 的 Gradle 多模块工程，按功能拆分为两个独立 APK 并共用底层引擎：

- `:core-automation`：免 Root 自动化底座（`MediaProjection` 录屏 + `AccessibilityService` 无障碍手势与输入 + Google ML Kit 离线中文 OCR + 9:16 游戏有效视口自动适配 + 暂停/停止控制）。
- `:core-updater`：软件内部自动更新组件（GitHub Releases `version.json` 检查、镜像加速前缀、SHA-256 校验、`FileProvider` 一键安装、以及离线卡库/技能表免重装热更新）。
- `:app-deck-importer`：**独立 App 1 — 通用卡组导入器**（已完成，直接复用仓库根目录 `ygocdb_cards.zip` 和 `skill_name_map.json`）。
- `:app-autofarm`：**独立 App 2 — 自动挂机助手**（后续接入，复用 `:core-automation` 与 `:core-updater`）。

## 云端自动打包与发版

推送 `android-deck-v*` 标签（例如 `git tag android-deck-v1.0.0 && git push origin android-deck-v1.0.0`）即可触发 `.github/workflows/build-android-deck.yml`：
1. 自动运行全部 JVM 单元测试；
2. 自动构建已签名 Release APK；
3. 自动生成带 SHA-256 校验的 `android-deck-version.json` 并发布至 GitHub Releases，供 App 内「检查软件更新」直接一键升级。

> 如需使用私人签名证书，可在仓库 Secrets 配置 `ANDROID_KEYSTORE_BASE64`、`ANDROID_KEYSTORE_PASSWORD`、`ANDROID_KEY_ALIAS`、`ANDROID_KEY_PASSWORD`；未配置时自动使用 `android/keystore/dev-release.jks` 保证多次发版签名一致、支持应用内覆盖升级。
