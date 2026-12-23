; yt-dlp 桌面版 per-user 一键安装脚本（当前用户目录安装，无 UAC；支持 /S 静默安装）
Unicode true
ManifestDPIAware true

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

!define APPNAME "yt-dlp 桌面版"
!define APPREG "Software\Microsoft\Windows\CurrentVersion\Uninstall\yt-dlp-desktop"
!define APPAPPPATHS "Software\Microsoft\Windows\CurrentVersion\App Paths\yt-dlp.exe"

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

Section "主程序" SEC_MAIN
  SetShellVarContext current
  SetOutPath "$INSTDIR"
  File /r /x "downloads" /x "*.log" "${APPDIR}\*.*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"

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
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  Delete "$DESKTOP\yt-dlp 桌面版.lnk"
  Delete "$SMPROGRAMS\yt-dlp 桌面版\yt-dlp 桌面版.lnk"
  Delete "$SMPROGRAMS\yt-dlp 桌面版\卸载 yt-dlp 桌面版.lnk"
  RMDir "$SMPROGRAMS\yt-dlp 桌面版"

  Delete "$INSTDIR\yt-dlp.exe"
  Delete "$INSTDIR\使用说明.txt"
  Delete "$INSTDIR\创建桌面快捷方式.vbs"
  Delete "$INSTDIR\version.txt"
  RMDir /r "$INSTDIR\_internal"
  Delete "$INSTDIR\Uninstall.exe"
  ; 仅移除空目录：绝不删除用户放在安装目录下的 downloads 或其他文件，也不动 %LOCALAPPDATA%\yt-dlp-desktop 设置
  RMDir "$INSTDIR"

  DeleteRegKey HKCU "${APPREG}"
  DeleteRegKey HKCU "${APPAPPPATHS}"
SectionEnd
