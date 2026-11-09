Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "F:\Projects\antigravity-tg-bot"
WshShell.Run Chr(34) & "F:\Projects\antigravity-tg-bot\.venv\Scripts\pythonw.exe" & Chr(34) & " src\main.py", 0, False
