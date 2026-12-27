Option Explicit
Dim shell, files, folder, command, argument, result
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
folder = files.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = folder
command = Quote(shell.ExpandEnvironmentStrings("%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe")) _
    & " -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File " & Quote(files.BuildPath(folder, "Launch-AzurPromilia.ps1"))
For Each argument In WScript.Arguments
    command = command & " " & Quote(argument)
Next
On Error Resume Next
result = shell.Run(command, 0, True)
If Err.Number <> 0 Then
    MsgBox "Unable to start the overlay: " & Err.Description & vbCrLf & "Open Debug Azur Promilia.cmd for details.", 16, "Better Symphoria 1.1"
    WScript.Quit 1
End If
On Error GoTo 0
If result <> 0 Then
    MsgBox "The overlay exited with an error." & vbCrLf & "Log: " & files.BuildPath(folder, ".cache\startup.log") & vbCrLf & "Open Debug Azur Promilia.cmd for details.", 16, "Better Symphoria 1.1"
End If
WScript.Quit result

Function Quote(value)
    Quote = Chr(34) & Replace(value, Chr(34), Chr(34) & Chr(34)) & Chr(34)
End Function
