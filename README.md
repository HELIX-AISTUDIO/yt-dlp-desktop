# yt-dlp desktop

基于 [yt-dlp](https://github.com/yt-dlp/yt-dlp) 的 Windows 桌面下载器：纯白 / 纯黑双主题、应用内独立登录窗口、剪贴板链接识别、批量解析、GitHub 云端自动更新。

> 仓库：https://github.com/HELIX-AISTUDIO/yt-dlp-desktop
> 最新版本下载（Releases）：https://github.com/HELIX-AISTUDIO/yt-dlp-desktop/releases/latest

当前源码版本：**v1.3.8**

## 功能特性

- **支持 1600+ 站点与 50 个精选平台**：B 站、YouTube、抖音、小红书、微博、红果短剧、TikTok、X、Instagram、网易云音乐等；支持任意含 `mp4 / m3u8 / mpd` 视频流的通用解析。其中红果短剧支持官网与分享短链识别（含剪贴板与批量提取）、官网直达与专属说明；其正片采用签名加密流分发，不做绕过破解，详情页/分享页链接会明确提示官方观看与公开直链替代方式。
- **快速上手内置依赖检查**：欢迎引导第 1 步实时展示随包内置的 yt-dlp / FFmpeg / Deno 与系统 WebView2 运行时状态，区分「已内置无需安装」与「按需官方下载」，提供核心在线更新、WebView2 官方下载与代理设置直达；说明浏览器仅按需用于 Cookie 导入。
- **清晰度与模式可选**：解析后按实际 formats 列出分辨率 / 编码 / 格式 / 预估体积；支持视频、仅音频（MP3 / M4A 内嵌封面）、仅字幕（SRT）、仅封面（JPG）与片段截取（`00:30-02:10`，前后端双重校验）。
- **应用内登录更安全**：登录窗口运行在独立 helper 子进程中，主窗口不开放 WebView2 调试端口；登录窗口关闭后进程树立即退出。账号档案使用 Windows DPAPI 加密保存，浏览器 Cookie 导入按目标平台域过滤，临时导出文件随机命名并强制清理。
- **诚实的登录态展示**：区分「已保存（未验证）/ 已验证 / 已失效过期」；目前仅 B 站在线校验，其他平台明确标注未验证；手动 `cookies.txt` 先校验 Netscape 7 列格式与平台域后才允许保存。
- **剪贴板识别（仅前台）**：复制视频链接切回可见且聚焦的窗口会弹出「立即解析」提示；支持全局开关；多链接按 URL 集合哈希去重；X / Esc / 遮罩只关闭本次，`不再提示` 才持久忽略，可在设置中一键恢复。
- **批量解析下载**：粘贴整页文本或拖拽 `.txt / .m3u` 到窗口任意位置（单文件 ≤5MB，总文本 ≤2MB，最多解析前 30 条）；支持停止解析、视频/音频/字幕/封面模式、清晰度、片段与字幕；合集条目可「单条打开」且不会清空批量结果。
- **可靠的任务队列**：并发 1–4、分片并发 4–32、实时速度/进度/阶段；解析与下载均支持取消并终止整个进程树（Windows Job Object 含 `KILL_ON_JOB_CLOSE` 主程序强杀兜底 + taskkill 回退）；取消会清理 `.part/.ytdl/.part-Frag*` 半成品；暂停/退出保留临时文件以便续传；重启提示中断任务，点击「继续」恢复；自动重试可停止。
- **保存设置事务化**：写盘成功后才提交内存，失败返回明确错误并保留旧值；文件名模板禁止路径分隔符、`..`、盘符和 Windows 保留名。
- **云端自动更新（fail-closed）**：仅接受 HTTPS 清单，`sha256` 必须为 64 位十六进制；`update_url` 限定 GitHub Releases 前缀；版本号严格校验并防止路径穿越；解压限制成员数量/大小/总大小；强制校验包内 `version.txt`、`_internal` 结构；`update_ytdlp` 先获取官方 `SHA2-256SUMS` 校验哈希再执行与替换，失败保留备份。
- **隐私保护**：日志脱敏覆盖代理账密、Cookie/Authorization、签名参数、本机用户名路径；诊断包 `info.json` 递归脱敏并最小化；设置导出不包含代理凭据、Cookie 路径与账号档案；设置/Cookie/账号/任务文件写后收紧为当前用户 + SYSTEM 的显式 DACL。
- **打包与交付**：根目录仅保留 `yt-dlp-desktop/`（桌面版）、`cli/`（命令行版）、`VideoGrab/`（源码）与说明；构建资产通过 `tools/build_assets.lock.json` 固定版本与 SHA-256；发布包排除 `downloads/` 等运行产物；按说明提供使用说明与快捷方式脚本。

## 界面与设计语言

- 近白 / 近黑双主题：浅色纯白 `#ffffff`，深色纯黑 `#000000`；发丝边框、无渐变装饰。
- 大标题双色排版（「下载 **视频**」「支持 **平台**」「偏好 **设置**」）。
- 视觉细节、动效、弹窗焦点陷阱、Escape/遮罩关闭行为、高对比度颜色在 `web/style.css` 中集中定义；前端启用 CSP，移除内联事件处理器，缩略图仅允许 https。

## 目录结构

```
app.py                     主程序（Python 3.12 + pywebview / WebView2）
web/                       前端界面（index.html / style.css / app.js）
web/logos/                 精选平台的品牌 Logo
platforms.json             精选平台目录数据（国内平台 / 海外平台 / 通用解析）
extractors.json            yt-dlp 可用提取器清单
assets/                    应用图标（app.ico / app.png）
version.json               云端更新清单（版本号、更新日志、更新包地址、SHA-256）
tools/release.py           发布脚本（生成更新包 / 完整包并发布 GitHub Release）
tools/prepare_build_assets.py  按资产锁下载并校验 yt-dlp / ffmpeg / deno 构建资产
tools/build_assets.lock.json   固定版本 + SHA-256 的构建资产锁
tools/requirements-build.txt   带哈希锁定的构建/测试依赖
tools/check_release.py     版本一致性检查（tag == APP_VERSION == version.json）
tests/                     pytest 后端/安全/更新/任务测试（82 项）
tests/frontend.test.mjs    jsdom 前端 DOM/交互测试（17 项）
package.json / package-lock.json  前端测试依赖（jsdom）
.github/workflows/         GitHub Actions：推送 v* 标签自动构建并发布
使用说明.txt               最终用户说明文档
创建桌面快捷方式.vbs       生成桌面快捷方式的脚本
```

## 本地开发与测试（Windows / Python 3.12）

```powershell
# 1) 安装哈希锁定的构建与测试依赖
python -m pip install --require-hashes -r tools/requirements-build.txt

# 2) 后端测试 + 前端 DOM 测试
python -m pytest tests -q
npm ci --no-audit --no-fund
npm run test:frontend
```

源码模式下 `app.py` 会在当前目录或上级目录的 `cli/` 中寻找 `yt-dlp.exe` / `ffmpeg.exe`；正式打包版只信任自身 `_internal/bin` 中的随包二进制。

## 本地打包

```powershell
# 下载并校验锁定版本的 yt-dlp / ffmpeg / deno / NSIS 安装器构建工具
python tools/prepare_build_assets.py

python -m PyInstaller --noconfirm --clean --onedir --windowed --name "yt-dlp" `
  --icon "assets/app.ico" --add-data "web;web" --add-data "platforms.json;." `
  --add-data "extractors.json;." --add-data "assets;assets" --collect-all webview `
  --collect-all pythonnet --collect-all clr_loader --collect-all pystray `
  --collect-submodules PIL --exclude-module PyQt5 --exclude-module PyQt6 `
  --exclude-module PySide2 --exclude-module PySide6 --exclude-module tkinter `
  --exclude-module numpy --exclude-module matplotlib --exclude-module pandas app.py

$appDir = "pack/yt-dlp-desktop"
New-Item -ItemType Directory -Force -Path "$appDir/_internal/bin" | Out-Null
Copy-Item "dist/yt-dlp/*" $appDir -Recurse -Force
Copy-Item "build_assets/yt-dlp.exe","build_assets/ffmpeg.exe","build_assets/ffprobe.exe","build_assets/deno.exe" "$appDir/_internal/bin/" -Force
Copy-Item "使用说明.txt","创建桌面快捷方式.vbs" "$appDir/" -Force

# 生成一键安装包 + 更新包 + 全量 zip + SHA256SUMS.txt 与 version.json（不发布）
python tools/release.py --app-dir pack/yt-dlp-desktop --version 1.3.8 --build-installer
```

安装包脚本位于 `installer/yt-dlp-desktop.nsi`（NSIS 3 MUI2，`RequestExecutionLevel user` 当前用户安装、免 UAC，默认装到 `%LOCALAPPDATA%\Programs\yt-dlp-desktop`；支持 `/S` 静默安装和 `/D=<路径>` 自定义目录；卸载不删除用户下载文件与 `%LOCALAPPDATA%\yt-dlp-desktop` 配置）。

独立分发目录结构：

```
yt-dlp-desktop/
  yt-dlp.exe                PyInstaller GUI 启动器
  _internal/                Python 运行库、前端界面、平台图标、WebView2 组件
  _internal/bin/yt-dlp.exe  yt-dlp 官方可执行文件
  _internal/bin/ffmpeg.exe  音视频合并 / 音频转换
  _internal/bin/ffprobe.exe 媒体信息探测
  _internal/bin/deno.exe    JavaScript 运行时
  使用说明.txt / 创建桌面快捷方式.vbs
  downloads/                默认下载目录（首次启动创建）
```

## 更新机制（维护者必读）

客户端与云端通过仓库根目录的 `version.json` 连接：

```json
{
  "version": "1.3.8",
  "published_at": "2026-12-23",
  "notes": ["本次更新内容 1"],
  "update_url": "https://github.com/HELIX-AISTUDIO/yt-dlp-desktop/releases/download/v1.3.8/yt-dlp-desktop-update.zip",
  "update_size": 20076902,
  "sha256": "<64 位十六进制 SHA-256>",
  "download_url": "https://github.com/HELIX-AISTUDIO/yt-dlp-desktop/releases/download/v1.3.8/yt-dlp-desktop-win64.zip",
  "full_size": 164340745
}
```

客户端检查顺序（任一可达且通过字段校验即可）：

1. `https://github.com/HELIX-AISTUDIO/yt-dlp-desktop/releases/latest/download/version.json`
2. `https://raw.githubusercontent.com/HELIX-AISTUDIO/yt-dlp-desktop/main/version.json`
3. `https://cdn.jsdelivr.net/gh/HELIX-AISTUDIO/yt-dlp-desktop@latest/version.json`
4. `https://cdn.jsdelivr.net/gh/HELIX-AISTUDIO/yt-dlp-desktop@main/version.json`

更新流程：`check_update` 拉取并校验清单并缓存；`start_update` 复用缓存，下载更新包（有活跃任务会先确认），校验字节数、`sha256`、解压限制、`version.txt` 与 `_internal` 结构后进入 `ready`；`apply_update` 原子置 `applying`，由 `%LOCALAPPDATA%\yt-dlp-desktop\updates\apply_update.ps1` 在确认旧进程退出（最长等待 20 秒）后完整备份旧 `_internal`（含 `bin`）并替换文件、复制保留 `bin` 核心组件，替换完成后才写入 `pending_version.txt`；若替换异常或新版 4 秒存活检查失败，会回滚完整旧 `_internal`（含 `bin`）与旧 exe 并清除 `pending_version.txt`。正常更新保留大组件 `_internal/bin`，用户设置与登录态不受影响。

### 发布新版本

1. 修改 `app.py` 的 `APP_VERSION` 与 `version.json` 的 `version` / `notes` / `published_at`。
2. 提交并推送 `main`，然后打标签并推送（示例：`v1.3.8`）。
3. GitHub Actions 会安装 `tools/requirements-build.txt` 哈希锁定依赖，运行后端与前端测试，调用 `tools/prepare_build_assets.py` 校验下载资产，完成 PyInstaller 构建、复制说明与 vbs、检查包结构后调用 `tools/release.py --publish` 创建 Release（上传更新包、完整包、`version.json`）。源码树中的 `version.json` 使用未发布的占位校验字段（`sha256: ""`），避免与 CI 构建产物哈希不一致；tag 发布成功后工作流会自动把 **CI 实际产物计算出的** `version.json` 提交并推送回 `main`（本地 `--push-manifest` 手动发布同理，只在 Release 创建成功后 push）。
