Set WshShell = CreateObject("WScript.Shell")
Set FSO = CreateObject("Scripting.FileSystemObject")
ProjectDir = FSO.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = ProjectDir
WshShell.Run Chr(34) & ProjectDir & "\.venv\Scripts\pythonw.exe" & Chr(34) & " " & Chr(34) & ProjectDir & "\src\main.py" & Chr(34), 0, False
