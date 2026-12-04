Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
pythonw = baseDir & "\.venv\Scripts\pythonw.exe"
mainScript = baseDir & "\main.py"
shell.Run """" & pythonw & """ """ & mainScript & """ --start-hidden --notify-ready", 0, False
