Option Explicit
Dim shell, files, directory, command, code
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
directory = files.GetParentFolderName(WScript.ScriptFullName)
command = Chr(34) & shell.ExpandEnvironmentStrings("%SystemRoot%") & "\System32\WindowsPowerShell\v1.0\powershell.exe" & Chr(34)
command = command & " -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File " & Chr(34) & directory & "\vitrina.ps1" & Chr(34) & " launch"
code = shell.Run(command, 0, True)
If code <> 0 Then MsgBox "Vitrina could not start. Close Firefox Developer Edition and run vitrina repair in a terminal for details.", vbExclamation, "Vitrina"
WScript.Quit code
