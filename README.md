# yt-dlp desktop

基于 [yt-dlp](https://github.com/yt-dlp/yt-dlp) 的 Windows 桌面下载器：极简纯白 / 纯黑双主题、应用内一键登录、剪贴板链接识别、批量解析、GitHub 云端自动更新。

> 仓库：https://github.com/HELIX-AISTUDIO/yt-dlp-desktop
> 最新版本下载（Releases）：https://github.com/HELIX-AISTUDIO/yt-dlp-desktop/releases/latest

## 功能特性

- **支持 1600+ 站点**：B 站、YouTube、抖音、小红书、微博、新片场、芒果TV、央视网、梨视频、美拍、喜马拉雅、Kick、Rumble、BitChute、Odysee、PeerTube、BBC iPlayer、Apple Podcasts、TwitCasting、AbemaTV、Viu、VK、Rutube、Streamable、Weverse、Twitch、Reddit、Vimeo、SoundCloud 等；以及任意含 `mp4 / m3u8 / mpd` 视频流的网页。
- **49 个精选平台目录**：按「国内平台 / 海外平台 / 通用解析」分组，每个平台配有彩色品牌 Logo，标注适配的提取器数量、是否需登录解锁最高清。
- **清晰度可选**：解析后列出实测画质（分辨率 / 编码 / 格式 / 预估体积）；支持仅音频（MP3 / M4A 内嵌封面）、字幕下载、直播录制。
- **应用内一键登录（傻瓜式）**：点击平台 → 应用内弹出 WebView2 登录窗口 → 扫码或登录 → 自动识别并保存登录态（Cookie 快照），无需安装浏览器扩展、无需导出 `cookies.txt`、无需关闭系统浏览器。已登录平台显示绿色「已登录」标记；仅对「需要登录才能解锁最高清画质」的平台提示登录。
- **剪贴板链接识别（IDM 式）**：复制视频链接或含链接的分享文案，切回 yt-dlp 窗口即自动弹出「是否立即解析并下载？」；仅窗口可见且在前台时检测，后台 / 最小化完全不打扰；忽略后同一内容不再提示。
- **批量解析下载**：粘贴整页网页文本或多个链接，自动提取其中所有支持的视频链接（最多 30 条、去重、跳过无关网页），逐条并发解析并可一键全部加入下载队列。
- **下载队列**：并发任务数可调（1–4）、分片并发、实时百分比 / 速度 / 剩余时间、阶段提示（合并 / 提取音频 / 写入封面）、失败重试、取消、打开所在文件夹。
- **云端自动更新**：启动时自动检查 GitHub 上的 `version.json` 清单，发现新版本弹出「发现新版本」通知弹窗（含更新日志）；点击「立即更新」下载更新包 → 校验 SHA-256 → 自动替换并重启。也可在「设置 → 组件与更新」手动检查 / 更新 yt-dlp 核心。
- **纯白默认主题**：画布 / 侧栏 / 卡片纯白 `#ffffff` + 发丝线框；可随时切换纯黑深色主题；支持侧栏折叠。
- **单实例守护 / 开机自启动 / 托盘固定**：重复打开不会多开窗口；设置 → 系统集成可开关开机自动启动。

## 界面与设计语言

- 近白 / 近黑两层画布，卡片与输入使用 1px 发丝边框，不使用渐变、发光或玻璃拟态。
- 大标题双色排版（「下载 **视频**」「支持 **平台**」「偏好 **设置**」），正文三级灰阶。
- 纯白主题 · Brushed Reel：`#f4f5f6` 冷银白画布 · `#eef0f2` 侧栏 · `#ffffff` 卡片 · `#dadde0` 发丝线 · `#e7e9eb` 次级面 · `#9ea3a8` 银灰 · `#15181c` 黑色读数条主按钮 · `#e8392b` 唯一红色点缀。
- 纯黑主题 · Lunar Ledger：`#000000` 纯黑舞台 · `#0b0b0c` 卡片 · `#1f1f22` 发丝线 · `#ffffff` 文字 · `#f1f3f0` 月白药丸选中态 / 主按钮 · `#e6e6e3` / `#bdbdba` 灰阶。

## 目录结构

```
app.py                 主程序（Python 3.12 + pywebview / WebView2）
web/                   前端界面（index.html / style.css / app.js）
web/logos/             49 个平台的彩色品牌 Logo
platforms.json         精选平台目录数据（国内平台 / 海外平台 / 通用解析）
extractors.json        yt-dlp 可用提取器清单（由 --list-extractors 生成）
assets/                应用图标（app.ico / app.png）
version.json           云端更新清单（版本号、更新日志、更新包地址与校验值）
tools/release.py       本地打包发布脚本（生成更新包 / 完整包并发布 GitHub Release）
.github/workflows/     GitHub Actions：推送 v* 标签自动构建并发布
使用说明.txt           分发给最终用户的说明文档
```

## 本地运行与打包（Windows）

运行环境：Python 3.12、`pip install pywebview pythonnet pyinstaller`

```powershell
# 开发运行
python app.py

# 打包（onedir 目录版）
python -m PyInstaller --noconfirm --clean --onedir --windowed --name "yt-dlp" `
  --icon "assets/app.ico" --add-data "web;web" --add-data "platforms.json;." `
  --add-data "extractors.json;." --collect-all webview --collect-all pythonnet `
  --collect-all clr_loader --exclude-module PyQt5 --exclude-module PyQt6 `
  --exclude-module PySide2 --exclude-module PySide6 --exclude-module tkinter `
  --exclude-module PIL --exclude-module numpy --exclude-module matplotlib `
  --exclude-module pandas app.py
```

独立分发目录由以下内容组成：

```
yt-dlp-desktop/
  yt-dlp.exe            主程序（PyInstaller 产物）
  _internal/            Python 运行库、前端界面、平台图标、WebView2 组件
  bin/yt-dlp.exe        yt-dlp 官方可执行文件
  bin/ffmpeg.exe        音视频合并 / 音频转换
  bin/ffprobe.exe       媒体信息探测
  bin/deno.exe          JavaScript 运行时（YouTube 高清格式求解）
  使用说明.txt / 创建桌面快捷方式.vbs
```

## 更新机制（维护者必读）

客户端与云端通过仓库根目录的 `version.json` 连接：

```json
{
  "version": "2.2.0",
  "published_at": "2026-12-23",
  "notes": ["本次更新内容 1", "本次更新内容 2"],
  "update_url": "https://github.com/HELIX-AISTUDIO/yt-dlp-desktop/releases/download/v2.2.0/yt-dlp-desktop-update.zip",
  "update_size": 12512770,
  "sha256": "<更新包 sha256>",
  "download_url": "https://github.com/HELIX-AISTUDIO/yt-dlp-desktop/releases/download/v2.2.0/yt-dlp-desktop-win64.zip"
}
```

客户端检查顺序（任一可达即可）：

1. `https://raw.githubusercontent.com/HELIX-AISTUDIO/yt-dlp-desktop/main/version.json`
2. `https://cdn.jsdelivr.net/gh/HELIX-AISTUDIO/yt-dlp-desktop@main/version.json`
3. `https://github.com/HELIX-AISTUDIO/yt-dlp-desktop/releases/latest/download/version.json`

发现远端 `version` 大于本机版本时，会在启动后弹出「发现新版本」通知弹窗；更新包只包含 `yt-dlp.exe` 与 `_internal/`（约 12 MB），下载后校验 `sha256`，再由 `%LOCALAPPDATA%\yt-dlp-desktop\updates\apply_update.ps1` 在本进程退出后替换文件并自动重启。`bin/` 大组件与用户设置、登录态不受影响。

### 发布一个新版本

**方式 A：推送标签，由 GitHub Actions 自动构建发布（推荐）**

1. 修改 `app.py` 中的 `APP_VERSION` 为新的版本号（如 `2.3.0`）。
2. 修改 `version.json` 中的 `version`、`published_at`、`notes`（`notes` 会展示给所有用户的更新弹窗）。
3. 提交并推送到 `main`，然后打标签并推送：

```bash
git commit -am "release v2.3.0"
git push origin main
git tag v2.3.0
git push origin v2.3.0
```

`.github/workflows/release.yml` 会在 `windows-latest` 上自动下载 yt-dlp / ffmpeg / deno、执行 PyInstaller 构建、生成 `yt-dlp-desktop-update.zip` 与 `yt-dlp-desktop-win64.zip`、回填 `sha256` / `update_size` 并创建 GitHub Release（附带三个资产：更新包、完整包、`version.json`）。发布完成后，所有已安装客户端会在下次启动或 6 小时轮询时收到更新弹窗通知。

**方式 B：本地构建后一键发布**

```powershell
# 先在本地完成 PyInstaller 构建并组装好 pack\yt-dlp-desktop（含 bin/）
pip install pyinstaller
python tools/release.py --app-dir pack\yt-dlp-desktop --version 2.3.0 --publish
```

`tools/release.py` 会生成两个 zip、更新 `version.json`（含 sha256 与体积）、提交并推送清单到 `main`、调用 `gh release create` 上传资产。需要本机已登录 `gh auth login`。

> 客户端仅在发现「比本机新」的版本时弹窗；用户点「稍后提醒」后同一版本不再弹出（记录在设置中），仍可在「设置 → 组件与更新」手动检查更新。上一次发布留下的 `update-skipped` 版本不会阻止更新版本号的再次提醒。

## 配置与数据位置

- 设置、登录态 Cookie 快照、内置浏览器配置、更新缓存：`%LOCALAPPDATA%\yt-dlp-desktop`
- 默认下载目录：程序目录下的 `downloads\`
- 日志：`%LOCALAPPDATA%\yt-dlp-desktop\app.log`

## 免责声明

本项目仅提供下载工具，不破解任何 DRM；Netflix / Disney+ / Spotify 等订阅流媒体与国内平台 VIP 加密正片、微信视频号、网盘 / BT / 磁力链接均不支持。请仅下载你有权保存的内容，并遵守各平台服务条款与当地法律法规。
