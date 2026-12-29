# yt-dlp desktop

基于 [yt-dlp](https://github.com/yt-dlp/yt-dlp) 的 Windows 桌面下载器：纯白 / 纯黑双主题、应用内独立登录窗口、剪贴板链接识别、批量解析、GitHub 云端自动更新。

> 仓库：https://github.com/HELIX-AISTUDIO/yt-dlp-desktop
> 最新版本下载（Releases）：https://github.com/HELIX-AISTUDIO/yt-dlp-desktop/releases/latest

当前源码版本：**v1.7.0**　桌面版作者：**HELIX**

## 功能特性

- **下载中心**可查看实时总速度，按任务状态切换看板和列表。在左侧筛选任务，或用右上方的搜索框查找标题和作者。批量操作仅作用于当前筛选结果。
- **支持 1600+ 站点与 51 个精选平台**，包括 B 站、YouTube、抖音、小红书等。红果短剧提供链接识别和官网入口，受保护正片不支持下载。
- **抖音**短链或视频链接遇到会话失效时，会尝试从抖音官方公开分享页获取同一作品。实际画质以分享页提供的视频为准。仍无法解析时可直接进入抖音登录。
- **小红书**请粘贴「分享 → 复制链接」取得的完整链接，保留问号后面的内容。解析成功后优先使用已取得的视频地址下载。若网页跳转到登录页，可从错误提示直接进入小红书登录。
- **微信视频号**支持获准保存的公开作品。粘贴单条分享链接，点击「解析」或按回车，即确认将本条链接交给 [MTO](https://v.mtotech.com/privacy.html) 和腾讯元宝解析。MTO 可能记录链接和 IP。软件只发送去掉查询参数的作品链接，不附带账号、Cookie 或其他剪贴板内容。仅粘贴或批量识别时不会自动外发。封面在左侧显示，封面不可用时尝试从视频开头提取画面。临时媒体地址不写入任务记录。
- **下载选项**包括按作品和输出条件跳过重复下载、多时间段独立保存、按章节选择、跨 100 集选取区间、优先 H.264/AAC 的 MP4 封装、按本机时间等待开播。剪辑模式不会强制转码，直播预约需要保持电脑唤醒和程序运行。
- **快速上手内置依赖检查**：欢迎引导第 1 步实时展示随包内置的 yt-dlp / FFmpeg / Deno 与系统 WebView2 运行时状态，区分「已内置无需安装」与「按需官方下载」，提供核心在线更新、WebView2 官方下载与代理设置直达；说明浏览器仅按需用于 Cookie 导入。
- **清晰度与模式可选**：解析后按实际 formats 列出分辨率 / 编码 / 格式 / 预估体积；支持视频、仅音频（MP3 / M4A 内嵌封面）、仅字幕（SRT）、仅封面（JPG）与片段截取（`00:30-02:10`，前后端双重校验）。视频模式自动识别 `acodec=None` 的 HLS 分离音轨组并合并音轨，降级链中所有 `/` 兜底项均保证带音频（`+ba` 或渐进流 `best`）；成品落盘后通过 `ffprobe` 检测音轨，意外无声自动补拉音轨一次（失败恢复原文件并报错），源本身无音轨时明确标注「源无音轨」。
- **应用内登录更安全、更顺手**：登录窗口运行在独立 helper 子进程中，主窗口不开放 WebView2 调试端口；登录窗口关闭后进程树立即退出。点击登录先自动扫描本机浏览器已登录账号，可一键复用；也支持用系统浏览器登录并自动识别本次新登录（Google / Apple 第三方验证跳转后关闭浏览器即可回传），后台仅在本机登录 Cookie 相对登录前发生变化时自动完成，避免误用旧账号；导入会合并到账号档案、保留已有平台账号。Chromium App-Bound 加密无法直读时明确引导 cookies.txt，不再反复提示关闭浏览器；YouTube 仅认 youtube.com 域有效 Cookie。账号档案使用 Windows DPAPI 加密保存，临时导出文件随机命名并强制清理。
- **诚实的登录态展示**：区分「已保存（未验证）/ 已验证 / 已失效过期」；B 站、YouTube、微博、抖音、小红书 5 个平台支持在线校验，其他平台明确标注未验证；手动 `cookies.txt` 先校验 Netscape 7 列格式与平台域后才允许保存。
- **桌面悬浮窗**默认开启，拖动圆球可吸附到显示器左右边缘。悬停展开时本机识别单条链接，主动点击后按首选画质加入视频下载队列。视频号需再次确认发送。右键菜单可关闭，主界面右上角、设置和托盘可重新开启。
- **主窗口剪贴板识别**：复制视频链接切回可见且聚焦的窗口会弹出「立即解析」提示；支持全局开关；多链接按 URL 集合哈希去重；X / Esc / 遮罩只关闭本次，`不再提示` 才持久忽略，可在设置中一键恢复。
- **批量解析下载**：粘贴整页文本或拖拽 `.txt / .m3u` 到窗口任意位置（单文件 ≤5MB，总文本 ≤2MB，最多解析前 30 条）；支持停止解析、视频/音频/字幕/封面模式、清晰度、片段与字幕；合集条目可「单条打开」且不会清空批量结果。
- **可靠的任务队列**：并发 1–4、分片并发 4–32、实时速度/进度/阶段；解析与下载均支持取消并终止整个进程树（Windows Job Object 含 `KILL_ON_JOB_CLOSE` 主程序强杀兜底 + taskkill 回退）；取消会清理 `.part/.ytdl/.part-Frag*` 半成品；暂停/退出保留临时文件以便续传；重启提示中断任务，点击「继续」恢复；自动重试可停止。
- **下载加速与代理自适应**：内置 aria2c 多线程 HTTP 下载引擎优先接管普通 HTTP/HTTPS 文件（16 连接并发、自动跳过 SOCKS 代理/直播/片段截取），DASH/HLS 继续走原生分片并发（默认 16，可调 4–32）；可切换原生兼容模式。网络侧由后端默认自动跟随系统代理（规则/全局由本机代理软件分流）、TUN 虚拟网卡与直连（前端无手动开关），遵循 Windows 代理绕过列表；系统代理端口未监听或失败（含 SOCKS `TransportError`）时解析与下载都会自动改用直连重试，测速同时支持代理、TUN 与直连线路。侧栏采用紧凑宽度并在底部提供使用引导/下载文件夹/版本快捷栏。
- **保存设置事务化**：写盘成功后才提交内存，失败返回明确错误并保留旧值；文件名模板禁止路径分隔符、`..`、盘符和 Windows 保留名。
- **云端自动更新（fail-closed）**：仅接受 HTTPS 清单，`sha256` 必须为 64 位十六进制；`update_url` 限定 GitHub Releases 前缀；版本号严格校验并防止路径穿越；解压限制成员数量/大小/总大小；强制校验包内 `version.txt`、`_internal` 结构；`update_ytdlp` 先获取官方 `SHA2-256SUMS` 校验哈希再执行与替换，失败保留备份。自动检查更新支持 30 分钟轮询与切回前台（>15 分钟）补查，被其他弹窗遮挡时延后补弹（同版本单次运行只自动弹一次）；检查清单与下载更新包复用已配置/系统代理并自动回退直连。
- **隐私保护**：日志脱敏覆盖代理账密、Cookie/Authorization、签名参数、本机用户名路径；诊断包 `info.json` 递归脱敏并最小化；设置导出不包含代理凭据、Cookie 路径与账号档案；设置/Cookie/账号/任务文件写后收紧为当前用户 + SYSTEM 的显式 DACL。
- **打包与交付**：根目录仅保留 `yt-dlp-desktop/`（桌面版）、`cli/`（命令行版）、`VideoGrab/`（源码）与说明；构建资产通过 `tools/build_assets.lock.json` 固定版本与 SHA-256；发布包排除 `downloads/` 等运行产物；按说明提供使用说明与快捷方式脚本。

## 界面与设计语言

- 近白 / 近黑双主题：浅色纯白 `#ffffff`，深色纯黑 `#000000`；发丝边框、无渐变装饰。
- 大标题双色排版（「下载 **视频**」「支持 **平台**」「偏好 **设置**」）。
- 视觉细节、动效、弹窗焦点陷阱、Escape/遮罩关闭行为、高对比度颜色在 `web/style.css` 中集中定义；前端启用 CSP，移除内联事件处理器，缩略图仅允许 https。

## 目录结构

```
app.py                     主程序（Python 3.12 + pywebview / WebView2）
core/channels.py           视频号分享地址校验、第三方解析和临时媒体信息
core/choices.py            选集、章节、预约时间和已下载文件索引
web/                       前端界面（index.html / style.css / app.js）
web/logos/                 精选平台的品牌 Logo
platforms.json             精选平台目录数据（国内平台 / 海外平台 / 通用解析）
extractors.json            yt-dlp 可用提取器清单
assets/                    应用图标（app.ico / app.png）
version.json               云端更新清单（版本号、更新日志、更新包地址、SHA-256）
tools/release.py           发布脚本（生成更新包 / 完整包并发布 GitHub Release）
tools/prepare_build_assets.py  按资产锁下载并校验 yt-dlp / ffmpeg / deno / aria2 构建资产
tools/build_assets.lock.json   固定版本 + SHA-256 的构建资产锁
tools/requirements-build.txt   带哈希锁定的构建/测试依赖
tools/check_release.py     版本一致性检查（tag == APP_VERSION == version.json）
tests/                     pytest 后端/安全/更新/任务测试
tests/frontend.test.mjs    jsdom 前端 DOM/交互测试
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
Copy-Item "build_assets/aria2c.exe" "$appDir/_internal/aria2c.exe" -Force
Copy-Item "使用说明.txt","创建桌面快捷方式.vbs" "$appDir/" -Force

# 生成一键安装包 + 更新包 + 全量 zip + SHA256SUMS.txt 与 out_dir/version.json（不发布，默认不改写仓库根 version.json）
python tools/release.py --app-dir pack/yt-dlp-desktop --version 1.3.9 --build-installer
```

安装包脚本位于 `installer/yt-dlp-desktop.nsi`（NSIS 3 MUI2，`RequestExecutionLevel user` 当前用户安装、免 UAC，默认装到 `%LOCALAPPDATA%\Programs\yt-dlp-desktop`；启用 `AllowSkipFiles off`，安装/卸载前自动按路径精确检测 `$INSTDIR\` 下运行中进程，覆盖安装时安全替换 `_internal`，卸载时仅清理指向当前安装目录的开机自启项，且不删除用户下载文件与 `%LOCALAPPDATA%\yt-dlp-desktop` 配置）。

静默安装示例：

```powershell
yt-dlp-desktop-setup-win64.exe /S /D=D:\Tools\yt-dlp-desktop
```

> 注意：按 NSIS 规则，`/D=<路径>` **必须放在命令最后，且路径两端不要加引号**（即使路径中包含空格，例如 `/S /D=D:\My Tools\yt-dlp-desktop`）；安装器会主动拒绝非法 `/D=` 格式、相对路径段（`..`）、超长路径（>240 字符）、磁盘根目录或被普通文件占用的父路径，不会静默回退到默认目录。自动化脚本若需同步等待静默卸载并获取真实退出码，请传 `_?=<安装目录>`：`"<安装目录>\Uninstall.exe" /S _?=<安装目录>`。

独立分发目录结构：

```
yt-dlp-desktop/
  yt-dlp.exe                PyInstaller GUI 启动器
  _internal/                Python 运行库、前端界面、平台图标、WebView2 组件
  _internal/bin/yt-dlp.exe  yt-dlp 官方可执行文件
  _internal/bin/ffmpeg.exe  音视频合并 / 音频转换
  _internal/bin/ffprobe.exe 媒体信息探测
  _internal/bin/deno.exe    JavaScript 运行时
  _internal/aria2c.exe      多线程 HTTP 下载引擎（自动加速，更新包增量携带）
  使用说明.txt / 创建桌面快捷方式.vbs
  downloads/                默认下载目录（首次启动创建）
```

## 更新机制（维护者必读）

客户端与云端通过仓库根目录的 `version.json` 连接：

```json
{
  "version": "1.3.9",
  "published_at": "2026-12-24",
  "notes": ["本次更新内容 1"],
  "update_url": "https://github.com/HELIX-AISTUDIO/yt-dlp-desktop/releases/download/v1.3.9/yt-dlp-desktop-update.zip",
  "update_size": 21075116,
  "sha256": "<更新包 64 位十六进制 SHA-256>",
  "download_url": "https://github.com/HELIX-AISTUDIO/yt-dlp-desktop/releases/download/v1.3.9/yt-dlp-desktop-win64.zip",
  "full_size": 165344736,
  "installer_url": "https://github.com/HELIX-AISTUDIO/yt-dlp-desktop/releases/download/v1.3.9/yt-dlp-desktop-setup-win64.exe",
  "installer_size": 127239934,
  "installer_sha256": "<安装包 64 位十六进制 SHA-256>",
  "repo": "HELIX-AISTUDIO/yt-dlp-desktop"
}
```

每次正式 Release 除 `version.json` 外，还会随包上传 `SHA256SUMS.txt`，列出 `yt-dlp-desktop-setup-win64.exe`、`yt-dlp-desktop-update.zip` 与 `yt-dlp-desktop-win64.zip` 各自独立的 SHA-256 校验值；本地运行 `tools/release.py` 时更新包与全量 zip 均使用固定规范时间戳以保证相同输入可复现，默认仅写入 `--out-dir`（默认 `release-assets/`）而不会污染源码树根目录的 `version.json`。

客户端检查顺序（任一可达且通过字段校验即可）：

1. `https://github.com/HELIX-AISTUDIO/yt-dlp-desktop/releases/latest/download/version.json`
2. `https://raw.githubusercontent.com/HELIX-AISTUDIO/yt-dlp-desktop/main/version.json`
3. `https://cdn.jsdelivr.net/gh/HELIX-AISTUDIO/yt-dlp-desktop@main/version.json`（CI 发布成功后会自动触发 `purge.jsdelivr.net` 刷新 `@main` 缓存）

有活跃任务时，开始更新前会先确认。客户端在内存中校验更新包大小和 SHA-256，解压时检查路径、大小、版本号和目录结构。更新脚本等待旧进程退出，最长 20 秒，然后在安装盘暂存新版并备份旧程序。未变化的四个核心工具优先使用同卷硬链接，不支持时回退到复制。

替换完成后才写入 `pending_version.txt`。如果替换或启动检查失败，更新器会尝试恢复原程序和核心工具。更新成功或回滚完成后会清理本次解压目录。下次空闲启动和下一次更新前还会检查遗留的更新包和暂存目录。用户下载和登录数据不参与更新清理。

### 发布新版本

1. 修改 `app.py` 的 `APP_VERSION` 与 `version.json` 的 `version` / `notes` / `published_at`，同时将未发布版本的 `sha256`、`installer_sha256` 置空占位（`""`）、`update_size`、`installer_size` 置 `0` 并更新 `update_url` / `download_url` / `installer_url` 中的版本号，避免在合入 `main` 至 CI 构建完成前出现「新版本号配旧包哈希」的不一致清单。
2. 提交并推送 `main`，然后打标签并推送（格式严格为 `vX.Y.Z`，示例：`v1.3.9`；`tools/check_release.py` 使用严格正则 `^v?(\d+\.\d+\.\d+(?:\.\d+)?)$` 校验版本号）。
3. GitHub Actions 会安装 `tools/requirements-build.txt` 哈希锁定依赖，运行 `tools/check_release.py` 与前后端测试，调用 `tools/prepare_build_assets.py` 按哈希锁下载/复用并校验构建资产（且在 CI 中启用 `RELEASE_STRICT_NSIS=1` 禁止未锁定 NSIS 回退），完成 PyInstaller 构建、复制说明与 vbs、检查包结构后调用 `tools/release.py --build-installer --publish` 上传一键安装包、更新包、全量 zip、`version.json` 与 `SHA256SUMS.txt` 创建 Release；tag 触发发布成功后会自动基于最新 `origin/main` 回写实际产物的 `version.json`（绝不 force push），并容错刷新 jsDelivr `@main/version.json` 缓存。因此已发布版本在 `main` 根目录的 `version.json` 保存的是最近一次正式发布的真实校验字段，准备下一版本发布时再按第 1 步置占位。
