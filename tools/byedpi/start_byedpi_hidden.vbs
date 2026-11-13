Set WshShell = CreateObject("WScript.Shell")
WshShell.Run """F:\Projects\telegram-pc-controller\tools\byedpi\ciadpi.exe"" -i 127.0.0.1 -p 10800 --split 1 --disorder 3+s --auto=torst --tlsrec 1+s", 0, False
