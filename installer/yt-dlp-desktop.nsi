; yt-dlp 桌面版 per-user 一键安装脚本（当前用户目录安装，无 UAC；支持 /S 静默安装与 /D=<路径> 自定义目录）
; 静默自定义目录示例：yt-dlp-desktop-setup-win64.exe /S /D=D:\Tools\yt-dlp-desktop
; 注意：/D= 必须放在命令行最后，且路径两端不要加引号（即使路径含空格）。
Unicode true
ManifestDPIAware true
AllowSkipFiles off
SetOverwrite on

!ifndef VERSION
  !define VERSION "0.0.0"
!endif
!ifndef APPDIR
  !define APPDIR "pack\yt-dlp-desktop"
!endif
!ifndef OUTFILE
  !define OUTFILE "release-assets\yt-dlp-desktop-setup-win64.exe"
!endif

!include "MUI2.nsh"
!include "LogicLib.nsh"

!define APPNAME "yt-dlp 桌面版"
!define APPREG "Software\Microsoft\Windows\CurrentVersion\Uninstall\yt-dlp-desktop"
!define APPAPPPATHS "Software\Microsoft\Windows\CurrentVersion\App Paths\yt-dlp.exe"
!define RUNREG "Software\Microsoft\Windows\CurrentVersion\Run"
!define RUNVAL "yt-dlp"
!define MAX_INSTDIR_LEN 240

Name "${APPNAME}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\yt-dlp-desktop"
RequestExecutionLevel user
SetCompressor /SOLID lzma
CRCCheck on
BrandingText "${APPNAME} v${VERSION}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=2052 "ProductName" "${APPNAME}"
VIAddVersionKey /LANG=2052 "FileDescription" "${APPNAME} 安装程序"
VIAddVersionKey /LANG=2052 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "CompanyName" "HELIX-AISTUDIO"
VIAddVersionKey /LANG=2052 "LegalCopyright" "HELIX-AISTUDIO"

!ifndef ICONPATH
  !define ICONPATH "assets\app.ico"
!endif
!define MUI_ICON "${ICONPATH}"
!define MUI_UNICON "${ICONPATH}"
!define MUI_ABORTWARNING
!define MUI_DIRECTORYPAGE_TEXT_TOP "默认安装在当前用户目录下，不需要管理员权限；一般直接点「下一步」即可。$\r$\n"
!define MUI_FINISHPAGE_RUN "$INSTDIR\yt-dlp.exe"
!define MUI_FINISHPAGE_RUN_TEXT "立即启动 ${APPNAME}"

!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "SimpChinese"

; ============================================================================
; 安装器 / 卸载器通用辅助宏
; ============================================================================
!macro DEFINE_COMMON_HELPERS UN

; 去除路径尾部所有反斜杠（例如 "C:\App\\" -> "C:\App"；"C:\" -> "C:"）
Function ${UN}TrimTrailingSlash
  Exch $0
  Push $1
  Push $2
  ${Do}
    StrLen $1 $0
    ${If} $1 <= 0
      ${ExitDo}
    ${EndIf}
    StrCpy $2 $0 1 -1
    ${If} $2 != "\"
      ${ExitDo}
    ${EndIf}
    IntOp $1 $1 - 1
    StrCpy $0 $0 $1
  ${Loop}
  Pop $2
  Pop $1
  Exch $0
FunctionEnd

; 去除字符串首尾空白（空格与制表符）
Function ${UN}TrimWhitespace
  Exch $0
  Push $1
  Push $2
  ; 去前导空白
  ${Do}
    StrLen $1 $0
    ${If} $1 <= 0
      ${ExitDo}
    ${EndIf}
    StrCpy $2 $0 1
    ${If} $2 != " "
    ${AndIf} $2 != "$\t"
      ${ExitDo}
    ${EndIf}
    StrCpy $0 $0 "" 1
  ${Loop}
  ; 去尾部空白
  ${Do}
    StrLen $1 $0
    ${If} $1 <= 0
      ${ExitDo}
    ${EndIf}
    StrCpy $2 $0 1 -1
    ${If} $2 != " "
    ${AndIf} $2 != "$\t"
      ${ExitDo}
    ${EndIf}
    IntOp $1 $1 - 1
    StrCpy $0 $0 $1
  ${Loop}
  Pop $2
  Pop $1
  Exch $0
FunctionEnd

; 获取路径 Win32 文件属性；返回 -1 表示不存在，(& 16) 非 0 表示目录，(& 16) == 0 表示普通文件
Function ${UN}GetPathAttrs
  Exch $0
  Push $1
  System::Call 'kernel32::GetFileAttributesW(w r0) i .r1'
  StrCpy $0 $1
  Pop $1
  Exch $0
FunctionEnd

; 仅检测可执行文件路径严格位于 $INSTDIR\ 下的运行中进程（绝不按进程名误杀其他目录实例）
; 若检测到运行中进程：先尝试 CloseMainWindow 友好关闭并等待最多 ~5 秒；
; 仍占用时：静默模式返回非零错误码 3 中止，交互模式弹窗提示用户退出后重试或取消。
Function ${UN}EnsureTargetNotRunning
  Push $0
  Push $1
  Push $2
  Push $3
  Push $4
  Push $5
  Push $R0

  Push "$INSTDIR"
  Call ${UN}TrimTrailingSlash
  Pop $1
  ${If} $1 == ""
    Goto _etnr_done
  ${EndIf}

  ; 目标目录尚不存在（全新安装），不可能有位于其中的进程
  Push $1
  Call ${UN}GetPathAttrs
  Pop $2
  ${If} $2 == -1
    Goto _etnr_done
  ${EndIf}

  ; 优先使用原生 64 位 PowerShell（Sysnative），回退 $SYSDIR
  StrCpy $R0 "$WINDIR\Sysnative\WindowsPowerShell\v1.0\powershell.exe"
  ${Unless} ${FileExists} "$R0"
    StrCpy $R0 "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe"
  ${EndUnless}
  ${Unless} ${FileExists} "$R0"
    Goto _etnr_done
  ${EndUnless}

  System::Call 'kernel32::GetCurrentProcessId() i .r3'

_etnr_retry:
  ; 通过环境变量传递目标路径，彻底避免中文/空格/单引号导致的命令注入或转义问题
  System::Call 'kernel32::SetEnvironmentVariableW(w "YTDLP_TARGET_DIR", w r1)'
  System::Call 'kernel32::SetEnvironmentVariableW(w "YTDLP_SELF_PID", w r3)'

  nsExec::ExecToStack `"$R0" -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "$$d=$$env:YTDLP_TARGET_DIR;if(-not $$d){exit 0};$$p=[IO.Path]::GetFullPath($$d).TrimEnd('\')+'\';$$me=[int]$$env:YTDLP_SELF_PID;function G{try{$$l=Get-CimInstance Win32_Process -EA Stop}catch{try{$$l=Get-WmiObject Win32_Process -EA Stop}catch{try{$$l=Get-Process -EA 0|?{$$_.Path}|%{[pscustomobject]@{ProcessId=$$_.Id;ExecutablePath=$$_.Path}}}catch{$$l=@()}}};@($$l|?{$$_.ExecutablePath -and $$_.ProcessId -ne $$PID -and $$_.ProcessId -ne $$me -and $$_.ExecutablePath.StartsWith($$p,5) -and ([IO.Path]::GetFileName($$_.ExecutablePath) -ine 'Uninstall.exe')})};$$h=G;if(-not $$h){exit 0};foreach($$x in $$h){try{(Get-Process -Id $$x.ProcessId -EA 0).CloseMainWindow()|Out-Null}catch{}};for($$i=0;$$i -lt 16;$$i++){Start-Sleep -m 300;if(-not (G)){exit 0}};exit 2"`
  Pop $4
  Pop $5

  System::Call 'kernel32::SetEnvironmentVariableW(w "YTDLP_TARGET_DIR", i 0)'
  System::Call 'kernel32::SetEnvironmentVariableW(w "YTDLP_SELF_PID", i 0)'

  ${If} $4 == "0"
    Goto _etnr_done
  ${EndIf}

  ; 严格 fail-closed：除返回 0（确认无运行进程）外，包括 2（仍占用）及其他异常退出码/"error" 均拦截，绝不静默放行覆盖
  ${If} ${Silent}
    SetErrorLevel 3
    Abort
  ${Else}
    ${If} $4 == "2"
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "检测到目标目录中的 ${APPNAME} 正在运行：$\r$\n$1$\r$\n$\r$\n请先退出运行中的程序（包括系统托盘图标），然后点击「重试」继续，或点击「取消」中止操作。" IDRETRY _etnr_retry
    ${Else}
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "无法确认目标目录中是否有运行中的 ${APPNAME}（检测码：$4）：$\r$\n$1$\r$\n$\r$\n请先退出相关程序后点击「重试」，或点击「取消」中止操作。" IDRETRY _etnr_retry
    ${EndIf}
    SetErrorLevel 3
    Abort
  ${EndIf}

_etnr_done:
  Pop $R0
  Pop $5
  Pop $4
  Pop $3
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

!macroend

!insertmacro DEFINE_COMMON_HELPERS ""
!insertmacro DEFINE_COMMON_HELPERS "un."

; ============================================================================
; 安装目录校验与 /D= 参数边界防护（P-07）
; ============================================================================

; 校验给定安装目录是否合法：
; 1) 长度不超过 240 字符；
; 2) 必须是绝对驱动器路径（X:\...），且驱动器根目录存在；
; 3) 不能是磁盘根目录（如 C:\、D:\）；
; 4) 不含非法字符（" * ? < > | / 或多余的 :）；
; 5) 路径本身及所有已存在的父级均不能是普通文件。
; 栈输入：路径；栈输出："OK" 或错误描述
Function ValidateInstDirPath
  Exch $0
  Push $1
  Push $2
  Push $3
  Push $4
  Push $5
  Push $6

  ; 检查原始长度
  StrLen $1 $0
  ${If} $1 <= 0
    StrCpy $0 "安装路径不能为空。"
    Goto _vid_done
  ${EndIf}
  ${If} $1 > ${MAX_INSTDIR_LEN}
    StrCpy $0 "安装路径长度不能超过 ${MAX_INSTDIR_LEN} 个字符。"
    Goto _vid_done
  ${EndIf}

  ; 规范化尾部反斜杠
  Push $0
  Call TrimTrailingSlash
  Pop $0
  StrLen $1 $0
  ${If} $1 <= 0
    StrCpy $0 "安装路径不能为空。"
    Goto _vid_done
  ${EndIf}
  ${If} $1 > ${MAX_INSTDIR_LEN}
    StrCpy $0 "安装路径长度不能超过 ${MAX_INSTDIR_LEN} 个字符。"
    Goto _vid_done
  ${EndIf}

  ; 检查有效盘符（0..25 表示 A..Z，-1 表示非法）
  System::Call 'shlwapi::PathGetDriveNumberW(w r0) i .r2'
  ${If} $2 < 0
    StrCpy $0 "安装路径必须是以盘符开头的绝对路径（例如 D:\Tools\yt-dlp-desktop）。"
    Goto _vid_done
  ${EndIf}

  ; 拒绝磁盘根目录（去尾斜杠后长度为 2，如 "C:"）
  ${If} $1 <= 2
    StrCpy $0 "安装路径不能是磁盘根目录，请选择一个子文件夹。"
    Goto _vid_done
  ${EndIf}

  ; 必须是 X:\... 形式（第 2 个字符为 ':'，第 3 个字符为 '\'）
  StrCpy $2 $0 1 1
  StrCpy $3 $0 1 2
  ${If} $2 != ":"
  ${OrIf} $3 != "\"
    StrCpy $0 "安装路径格式无效，必须使用标准反斜杠绝对路径（例如 D:\Tools\yt-dlp-desktop）。"
    Goto _vid_done
  ${EndIf}

  ; 扫描索引 2 起是否包含非法路径字符，并拦截 "." / ".." 相对路径段
  StrCpy $4 2
  ${DoWhile} $4 < $1
    StrCpy $5 $0 1 $4
    ${If} $5 == '"'
    ${OrIf} $5 == "*"
    ${OrIf} $5 == "?"
    ${OrIf} $5 == "<"
    ${OrIf} $5 == ">"
    ${OrIf} $5 == "|"
    ${OrIf} $5 == "/"
    ${OrIf} $5 == ":"
      StrCpy $0 "安装路径包含非法字符（$5）。"
      Goto _vid_done
    ${EndIf}
    ${If} $5 == "\"
      IntOp $6 $4 + 1
      StrCpy $2 $0 2 $6
      ${If} $2 == ".."
        IntOp $6 $4 + 3
        ${If} $6 >= $1
          StrCpy $0 "安装路径不能包含相对路径段（..）。"
          Goto _vid_done
        ${EndIf}
        StrCpy $3 $0 1 $6
        ${If} $3 == "\"
          StrCpy $0 "安装路径不能包含相对路径段（..）。"
          Goto _vid_done
        ${EndIf}
      ${EndIf}
      IntOp $6 $4 + 1
      StrCpy $2 $0 1 $6
      ${If} $2 == "."
        IntOp $6 $4 + 2
        ${If} $6 >= $1
          StrCpy $0 "安装路径不能包含相对路径段（.）。"
          Goto _vid_done
        ${EndIf}
        StrCpy $3 $0 1 $6
        ${If} $3 == "\"
          StrCpy $0 "安装路径不能包含相对路径段（.）。"
          Goto _vid_done
        ${EndIf}
      ${EndIf}
    ${EndIf}
    IntOp $4 $4 + 1
  ${Loop}

  ; 检查驱动器根目录是否存在
  StrCpy $2 $0 3
  Push $2
  Call GetPathAttrs
  Pop $3
  ${If} $3 == -1
    StrCpy $0 "目标磁盘驱动器（$2）不存在或不可访问。"
    Goto _vid_done
  ${EndIf}
  IntOp $4 $3 & 16
  ${If} $4 == 0
    StrCpy $0 "目标磁盘根目录（$2）不是有效目录。"
    Goto _vid_done
  ${EndIf}

  ; 逐级向上检查自身及父路径，拒绝任一级为已存在的普通文件
  StrCpy $3 $0
  ${Do}
    Push $3
    Call GetPathAttrs
    Pop $4
    ${If} $4 != -1
      IntOp $5 $4 & 16
      ${If} $5 == 0
        StrCpy $0 "路径或其父级为已存在的普通文件，无法在此创建目录：$3"
        Goto _vid_done
      ${EndIf}
      ; 当前层级已是合法目录，停止向上检查
      ${ExitDo}
    ${EndIf}

    ; 向左寻找最后一个 '\' 以获取父级目录
    StrLen $6 $3
    IntOp $6 $6 - 1
    ${DoWhile} $6 > 2
      StrCpy $5 $3 1 $6
      ${If} $5 == "\"
        ${ExitDo}
      ${EndIf}
      IntOp $6 $6 - 1
    ${Loop}
    ${If} $6 <= 2
      ${ExitDo}
    ${EndIf}
    StrCpy $3 $3 $6
  ${Loop}

  StrCpy $0 "OK"

_vid_done:
  Pop $6
  Pop $5
  Pop $4
  Pop $3
  Pop $2
  Pop $1
  Exch $0
FunctionEnd

; 通过 Win32 GetCommandLineW 读取未经 NSIS exehead 剥除 /D= 的真实原始命令行：
; 拦截给 /D= 加引号、把 /S 或 /NCRC 放在 /D= 后面、/D= 为空或非法、或 NSIS 引擎静默回退到默认目录的情况
Function CheckCmdlineDArg
  Push $0
  Push $1
  Push $2
  Push $3
  Push $4
  Push $5
  Push $6
  Push $7
  Push $R7

  StrCpy $R7 "0" ; raw /S intent flag (even if /S was placed after /D= so ${Silent} is false)
  ; NSIS 3.x 引擎在进入 .onInit 前会截断剥除 $CMDLINE 中的 /D=...，必须调 GetCommandLineW 获取真实命令行
  System::Call 'kernel32::GetCommandLineW() t .r0'
  ${If} $0 == ""
    StrCpy $0 "$CMDLINE"
  ${EndIf}
  Push $0
  Call TrimWhitespace
  Pop $0
  StrLen $1 $0
  ${If} $1 <= 0
    Goto _ccd_done
  ${EndIf}

  ; 跳过首个 token（安装器可执行文件路径）
  StrCpy $2 0
  StrCpy $3 $0 1
  ${If} $3 == '"'
    IntOp $2 $2 + 1
    ${DoWhile} $2 < $1
      StrCpy $3 $0 1 $2
      IntOp $2 $2 + 1
      ${If} $3 == '"'
        ${ExitDo}
      ${EndIf}
    ${Loop}
  ${Else}
    ${DoWhile} $2 < $1
      StrCpy $3 $0 1 $2
      ${If} $3 == " "
      ${OrIf} $3 == "$\t"
        ${ExitDo}
      ${EndIf}
      IntOp $2 $2 + 1
    ${Loop}
  ${EndIf}

  ; 提取纯命令行参数串 $1
  StrCpy $1 $0 "" $2
  Push $1
  Call TrimWhitespace
  Pop $1
  StrLen $2 $1
  ${If} $2 < 2
    Goto _ccd_done
  ${EndIf}

  ; 预先检测参数中任意位置是否包含独立 /S（防止参数错序时触发弹窗挂死自动化脚本）
  StrCpy $3 0
  ${DoWhile} $3 < $2
    StrCpy $6 "0"
    ${If} $3 == 0
      StrCpy $6 "1"
    ${Else}
      IntOp $7 $3 - 1
      StrCpy $7 $1 1 $7
      ${If} $7 == " "
      ${OrIf} $7 == "$\t"
        StrCpy $6 "1"
      ${EndIf}
    ${EndIf}
    ${If} $6 == "1"
      StrCpy $7 $1 2 $3
      ${If} $7 == "/S"
        IntOp $7 $3 + 2
        ${If} $7 >= $2
          StrCpy $R7 "1"
        ${Else}
          StrCpy $7 $1 1 $7
          ${If} $7 == " "
          ${OrIf} $7 == "$\t"
            StrCpy $R7 "1"
          ${EndIf}
        ${EndIf}
      ${EndIf}
    ${EndIf}
    IntOp $3 $3 + 1
  ${Loop}

  ${If} $2 < 3
    Goto _ccd_done
  ${EndIf}

  ; 查找独立的 /D= 参数（NSIS StrCmp 默认不区分大小写；前缀必须是参数开头或空白）
  StrCpy $3 0
  StrCpy $4 ""
  StrCpy $5 "0" ; found flag
  ${DoWhile} $3 < $2
    StrCpy $6 "0"
    ${If} $3 == 0
      StrCpy $6 "1"
    ${Else}
      IntOp $7 $3 - 1
      StrCpy $7 $1 1 $7
      ${If} $7 == " "
      ${OrIf} $7 == "$\t"
        StrCpy $6 "1"
      ${EndIf}
    ${EndIf}
    ${If} $6 == "1"
      StrCpy $7 $1 3 $3
      ${If} $7 == "/D="
        IntOp $7 $3 + 3
        StrCpy $4 $1 "" $7
        StrCpy $5 "1"
        ${ExitDo}
      ${EndIf}
    ${EndIf}
    IntOp $3 $3 + 1
  ${Loop}

  ${If} $5 != "1"
    Goto _ccd_done
  ${EndIf}

  ; 检查 /D= 之后是否跟了 /S 或 /NCRC（违反 /D= 必须在最后的规则）
  StrLen $2 $4
  StrCpy $3 0
  ${DoWhile} $3 < $2
    StrCpy $6 $4 1 $3
    ${If} $6 == " "
    ${OrIf} $6 == "$\t"
      IntOp $7 $3 + 1
      StrCpy $6 $4 2 $7
      ${If} $6 == "/S"
        IntOp $7 $3 + 3
        ${If} $7 >= $2
          SetErrorLevel 2
          Abort
        ${EndIf}
        StrCpy $6 $4 1 $7
        ${If} $6 == " "
        ${OrIf} $6 == "$\t"
          SetErrorLevel 2
          Abort
        ${EndIf}
      ${EndIf}
      IntOp $7 $3 + 1
      StrCpy $6 $4 5 $7
      ${If} $6 == "/NCRC"
        IntOp $7 $3 + 6
        ${If} $7 >= $2
          SetErrorLevel 2
          Abort
        ${EndIf}
        StrCpy $6 $4 1 $7
        ${If} $6 == " "
        ${OrIf} $6 == "$\t"
          SetErrorLevel 2
          Abort
        ${EndIf}
      ${EndIf}
    ${EndIf}
    IntOp $3 $3 + 1
  ${Loop}

  ; 检查 /D= 参数中是否包含双引号（NSIS 禁止给 /D= 加引号）
  StrCpy $3 0
  ${DoWhile} $3 < $2
    StrCpy $6 $4 1 $3
    ${If} $6 == '"'
      ${IfNot} ${Silent}
      ${AndIf} $R7 != "1"
        MessageBox MB_OK|MB_ICONSTOP "命令行参数 /D= 格式错误：路径两端不能加引号，且 /D= 必须放在命令最后。$\r$\n$\r$\n正确示例：$\r$\nyt-dlp-desktop-setup-win64.exe /S /D=D:\Tools\yt-dlp-desktop"
      ${EndIf}
      SetErrorLevel 2
      Abort
    ${EndIf}
    IntOp $3 $3 + 1
  ${Loop}

  ; 去除尾部空白后校验是否为空或非法路径
  Push $4
  Call TrimWhitespace
  Pop $4
  ${If} $4 == ""
    ${IfNot} ${Silent}
    ${AndIf} $R7 != "1"
      MessageBox MB_OK|MB_ICONSTOP "命令行参数 /D= 不能为空。"
    ${EndIf}
    SetErrorLevel 2
    Abort
  ${EndIf}

  Push $4
  Call ValidateInstDirPath
  Pop $6
  ${If} $6 != "OK"
    ${IfNot} ${Silent}
    ${AndIf} $R7 != "1"
      MessageBox MB_OK|MB_ICONSTOP "命令行指定的安装目录无效：$4$\r$\n$6"
    ${EndIf}
    SetErrorLevel 2
    Abort
  ${EndIf}

  Push $4
  Call TrimTrailingSlash
  Pop $6
  Push "$INSTDIR"
  Call TrimTrailingSlash
  Pop $7
  StrCmp $6 $7 _ccd_done
  ${IfNot} ${Silent}
  ${AndIf} $R7 != "1"
    MessageBox MB_OK|MB_ICONSTOP "命令行参数 /D= 未能生效（安装器拒绝静默回退到默认目录）。$\r$\n请确认 /D= 放在命令最后、不加引号并使用合法反斜杠路径。"
  ${EndIf}
  SetErrorLevel 2
  Abort

_ccd_done:
  Pop $R7
  Pop $7
  Pop $6
  Pop $5
  Pop $4
  Pop $3
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

Function .onInit
  Call CheckCmdlineDArg
  Push "$INSTDIR"
  Call ValidateInstDirPath
  Pop $0
  ${If} $0 != "OK"
    ${IfNot} ${Silent}
      MessageBox MB_OK|MB_ICONSTOP "安装目录无效：$INSTDIR$\r$\n$0"
    ${EndIf}
    SetErrorLevel 2
    Abort
  ${EndIf}
FunctionEnd

Function .onVerifyInstDir
  Push "$INSTDIR"
  Call ValidateInstDirPath
  Pop $0
  ${If} $0 != "OK"
    Abort
  ${EndIf}
FunctionEnd

; ============================================================================
; 卸载专用：条件清理开机自启 Run 键（P-03）
; 仅当 HKCU\...\Run 的 "yt-dlp" 值精确指向当前 $INSTDIR\yt-dlp.exe 时才删除，
; 绝不误删共存绿色版或其他目录的开机自启设置。
; ============================================================================
Function un.CleanOwnAutostart
  Push $0
  Push $1
  Push $2
  Push $3

  ClearErrors
  ReadRegStr $0 HKCU "${RUNREG}" "${RUNVAL}"
  IfErrors _coa_done
  ${If} $0 == ""
    Goto _coa_done
  ${EndIf}

  ; 去掉首尾空白
  Push $0
  Call un.TrimWhitespace
  Pop $0

  ; 去掉可能成对存在的外层双引号
  StrLen $1 $0
  ${If} $1 >= 2
    StrCpy $2 $0 1
    StrCpy $3 $0 1 -1
    ${If} $2 == '"'
    ${AndIf} $3 == '"'
      IntOp $1 $1 - 2
      StrCpy $0 $0 $1 1
    ${EndIf}
  ${EndIf}

  Push $0
  Call un.TrimWhitespace
  Pop $0

  ; 规范化当前安装目录对应的 exe 路径
  Push "$INSTDIR"
  Call un.TrimTrailingSlash
  Pop $1
  StrCpy $1 "$1\yt-dlp.exe"

  ; NSIS StrCmp 默认忽略大小写精确比对
  StrCmp $0 $1 0 _coa_done
  DeleteRegValue HKCU "${RUNREG}" "${RUNVAL}"

_coa_done:
  Pop $3
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

; ============================================================================
; 安装段（P-01 + P-07 + P-08）
; ============================================================================
Section "主程序" SEC_MAIN
  SetShellVarContext current
  SetOverwrite on

  ; 1. 二次校验安装目录合法性
  Push "$INSTDIR"
  Call ValidateInstDirPath
  Pop $0
  ${If} $0 != "OK"
    ${IfNot} ${Silent}
      MessageBox MB_OK|MB_ICONSTOP "安装目录无效：$INSTDIR$\r$\n$0"
    ${EndIf}
    SetErrorLevel 2
    Abort
  ${EndIf}

  ; 2. 检测目标目录中运行中进程（仅按路径匹配 $INSTDIR\）
  Call EnsureTargetNotRunning

  ; 3. 创建并校验目标目录
  ClearErrors
  SetOutPath "$INSTDIR"
  IfErrors _inst_dir_fail
  Push "$INSTDIR"
  Call GetPathAttrs
  Pop $0
  ${If} $0 == -1
    Goto _inst_dir_fail
  ${EndIf}
  IntOp $1 $0 & 16
  ${If} $1 == 0
    Goto _inst_dir_fail
  ${EndIf}

  ; 4. 覆盖安装前安全备份旧 _internal 与旧 yt-dlp.exe（绝不触碰 downloads 与用户文件）
  StrCpy $R8 "0" ; 旧 _internal 已备份标志
  StrCpy $R9 "0" ; 旧 yt-dlp.exe 已备份标志

  Push "$INSTDIR\_internal.old_bak"
  Call GetPathAttrs
  Pop $0
  ${If} $0 != -1
    RMDir /r "$INSTDIR\_internal.old_bak"
  ${EndIf}
  ${If} ${FileExists} "$INSTDIR\yt-dlp.exe.old_bak"
    Delete "$INSTDIR\yt-dlp.exe.old_bak"
  ${EndIf}

  Push "$INSTDIR\_internal"
  Call GetPathAttrs
  Pop $0
  ${If} $0 != -1
    ClearErrors
    Rename "$INSTDIR\_internal" "$INSTDIR\_internal.old_bak"
    IfErrors _inst_lock_fail
    Push "$INSTDIR\_internal"
    Call GetPathAttrs
    Pop $0
    ${If} $0 != -1
      Goto _inst_lock_fail
    ${EndIf}
    StrCpy $R8 "1"
  ${EndIf}

  ${If} ${FileExists} "$INSTDIR\yt-dlp.exe"
    ClearErrors
    Rename "$INSTDIR\yt-dlp.exe" "$INSTDIR\yt-dlp.exe.old_bak"
    IfErrors _inst_rollback
    ${If} ${FileExists} "$INSTDIR\yt-dlp.exe"
      Goto _inst_rollback
    ${EndIf}
    StrCpy $R9 "1"
  ${EndIf}

  ; 5. 铺设新版文件与卸载器（禁用静默跳过，任意写入失败即回滚）
  ClearErrors
  SetOutPath "$INSTDIR"
  File /r /x "downloads" /x "*.log" "${APPDIR}\*.*"
  IfErrors _inst_rollback

  ${Unless} ${FileExists} "$INSTDIR\yt-dlp.exe"
    Goto _inst_rollback
  ${EndUnless}
  Push "$INSTDIR\_internal"
  Call GetPathAttrs
  Pop $0
  ${If} $0 == -1
    Goto _inst_rollback
  ${EndIf}

  ClearErrors
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  IfErrors _inst_rollback
  ${Unless} ${FileExists} "$INSTDIR\Uninstall.exe"
    Goto _inst_rollback
  ${EndUnless}

  ; 6. 文件与卸载器全部落盘成功后，清理旧备份并写入快捷方式与注册表
  ${If} $R8 == "1"
    RMDir /r "$INSTDIR\_internal.old_bak"
  ${EndIf}
  ${If} $R9 == "1"
    Delete "$INSTDIR\yt-dlp.exe.old_bak"
  ${EndIf}

  CreateDirectory "$SMPROGRAMS\yt-dlp 桌面版"
  CreateShortcut "$SMPROGRAMS\yt-dlp 桌面版\yt-dlp 桌面版.lnk" "$INSTDIR\yt-dlp.exe" "" "$INSTDIR\yt-dlp.exe" 0
  CreateShortcut "$SMPROGRAMS\yt-dlp 桌面版\卸载 yt-dlp 桌面版.lnk" "$INSTDIR\Uninstall.exe" "" "$INSTDIR\Uninstall.exe" 0
  CreateShortcut "$DESKTOP\yt-dlp 桌面版.lnk" "$INSTDIR\yt-dlp.exe" "" "$INSTDIR\yt-dlp.exe" 0

  WriteRegStr HKCU "${APPREG}" "DisplayName" "${APPNAME}"
  WriteRegStr HKCU "${APPREG}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${APPREG}" "Publisher" "HELIX-AISTUDIO"
  WriteRegStr HKCU "${APPREG}" "DisplayIcon" "$INSTDIR\yt-dlp.exe,0"
  WriteRegStr HKCU "${APPREG}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${APPREG}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegStr HKCU "${APPREG}" "InstallLocation" "$INSTDIR"
  WriteRegDWORD HKCU "${APPREG}" "NoModify" 1
  WriteRegDWORD HKCU "${APPREG}" "NoRepair" 1

  WriteRegStr HKCU "${APPAPPPATHS}" "" "$INSTDIR\yt-dlp.exe"
  WriteRegStr HKCU "${APPAPPPATHS}" "Path" "$INSTDIR"
  Goto _inst_ok

_inst_dir_fail:
  ${IfNot} ${Silent}
    MessageBox MB_OK|MB_ICONSTOP "无法创建安装目录：$INSTDIR$\r$\n请检查路径权限或更换目录后重试。"
  ${EndIf}
  SetErrorLevel 2
  Abort

_inst_lock_fail:
  ${IfNot} ${Silent}
    MessageBox MB_OK|MB_ICONSTOP "无法替换旧版程序文件（可能仍被其他进程占用）。安装已中止，原有程序未被破坏。"
  ${EndIf}
  SetErrorLevel 4
  Abort

_inst_rollback:
  ; 回滚到覆盖前的完整旧版，绝不写入新版 DisplayVersion
  ${If} $R8 == "1"
    RMDir /r "$INSTDIR\_internal"
    Rename "$INSTDIR\_internal.old_bak" "$INSTDIR\_internal"
  ${EndIf}
  ${If} $R9 == "1"
    Delete "$INSTDIR\yt-dlp.exe"
    Rename "$INSTDIR\yt-dlp.exe.old_bak" "$INSTDIR\yt-dlp.exe"
  ${EndIf}
  ${IfNot} ${Silent}
    MessageBox MB_OK|MB_ICONSTOP "写入程序文件失败（可能被占用或磁盘空间不足），已自动回滚旧版本，安装已中止。"
  ${EndIf}
  SetErrorLevel 4
  Abort

_inst_ok:
SectionEnd

; ============================================================================
; 卸载段（P-02 + P-03 + P-08）
; ============================================================================
Section "Uninstall"
  SetShellVarContext current

  ; 1. 卸载最开始先检测目标目录中运行中进程（尚未删除任何快捷方式、注册表或 Uninstall.exe）
  Call un.EnsureTargetNotRunning

  ; 1.5 在删除 yt-dlp.exe 前先原子重命名 _internal 做占用探针：
  ; 若外部进程锁住 _internal 内任意文件，立刻中止且保留完整旧版 yt-dlp.exe 与卸载入口，绝不造半残安装
  Push "$INSTDIR\_internal"
  Call un.GetPathAttrs
  Pop $0
  ${If} $0 != -1
    RMDir /r "$INSTDIR\_internal.uninst_probe"
    ClearErrors
    Rename "$INSTDIR\_internal" "$INSTDIR\_internal.uninst_probe"
    IfErrors _uninst_leftover
  ${EndIf}

  ; 2. 删除程序文件与已隔离的 _internal.uninst_probe（绝不触碰 $INSTDIR\downloads 与用户自建文件，也不动 %LOCALAPPDATA%\yt-dlp-desktop）
  Delete "$INSTDIR\yt-dlp.exe"
  Delete "$INSTDIR\使用说明.txt"
  Delete "$INSTDIR\创建桌面快捷方式.vbs"
  Delete "$INSTDIR\version.txt"
  Delete "$INSTDIR\yt-dlp.exe.old_bak"
  RMDir /r "$INSTDIR\_internal.uninst_probe"
  RMDir /r "$INSTDIR\_internal"
  RMDir /r "$INSTDIR\_internal.old_bak"

  ; 3. 校验主程序与 _internal（含探针目录）均已彻底删净；若仍有残留，保留卸载注册表项与 Uninstall.exe 并中止返回非零
  ${If} ${FileExists} "$INSTDIR\yt-dlp.exe"
    Goto _uninst_leftover
  ${EndIf}
  Push "$INSTDIR\_internal"
  Call un.GetPathAttrs
  Pop $0
  ${If} $0 != -1
    Goto _uninst_leftover
  ${EndIf}
  Push "$INSTDIR\_internal.uninst_probe"
  Call un.GetPathAttrs
  Pop $0
  ${If} $0 != -1
    Goto _uninst_leftover
  ${EndIf}

  ; 4. 核心文件确认删净后，再清理快捷方式、本目录对应的开机自启键、Uninstall.exe 与卸载注册表项
  Delete "$DESKTOP\yt-dlp 桌面版.lnk"
  Delete "$SMPROGRAMS\yt-dlp 桌面版\yt-dlp 桌面版.lnk"
  Delete "$SMPROGRAMS\yt-dlp 桌面版\卸载 yt-dlp 桌面版.lnk"
  RMDir "$SMPROGRAMS\yt-dlp 桌面版"

  Call un.CleanOwnAutostart

  Delete "$INSTDIR\Uninstall.exe"
  ; 仅移除空目录：绝不删除用户放在安装目录下的 downloads 或其他文件，也不动 %LOCALAPPDATA%\yt-dlp-desktop 设置
  RMDir "$INSTDIR"

  DeleteRegKey HKCU "${APPREG}"
  DeleteRegKey HKCU "${APPAPPPATHS}"
  Goto _uninst_ok

_uninst_leftover:
  ${IfNot} ${Silent}
    MessageBox MB_OK|MB_ICONSTOP "部分程序文件仍被占用，未能彻底删除。$\r$\n卸载已中止，并保留卸载入口；请先退出相关程序后重新卸载。"
  ${EndIf}
  SetErrorLevel 4
  Abort

_uninst_ok:
SectionEnd
