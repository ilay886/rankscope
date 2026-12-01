' Starts RankScope hidden in the background (no window). Used by "autostart-on.bat".
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = dir
If Not fso.FileExists(dir & "\.venv\Scripts\python.exe") Then
  MsgBox "Run run.bat once first so RankScope can set itself up.", 48, "RankScope"
  WScript.Quit
End If
If Not fso.FolderExists(dir & "\data") Then fso.CreateFolder(dir & "\data")
sh.Run "cmd /c "".venv\Scripts\python.exe"" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 > ""data\rankscope.log"" 2>&1", 0, False
