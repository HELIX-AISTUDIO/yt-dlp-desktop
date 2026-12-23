Option Explicit
Dim ws, fso, exePath, lnkPath, lnk
Set ws = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
exePath = fso.BuildPath(fso.GetParentFolderName(WScript.ScriptFullName), "yt-dlp.exe")
lnkPath = ws.SpecialFolders("Desktop") & "\yt-dlp.lnk"
Set lnk = ws.CreateShortcut(lnkPath)
lnk.TargetPath = exePath
lnk.WorkingDirectory = fso.GetParentFolderName(exePath)
lnk.IconLocation = exePath & ",0"
lnk.Description = "yt-dlp"
lnk.Save
MsgBox "Desktop shortcut created: yt-dlp", vbInformation, "yt-dlp"
