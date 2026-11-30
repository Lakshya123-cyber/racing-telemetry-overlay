Option Explicit

Dim shell, files, folder, arguments, item, command, result
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
folder = files.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = folder
shell.Environment("PROCESS")("ACC_OVERLAY_HIDDEN") = "1"

arguments = ""
For Each item In WScript.Arguments
    arguments = arguments & " " & Quoted(item)
Next

' Hide the entire setup/application process tree, including first-run pip.
' Keep errors available in a file instead of leaving a console open.
command = Quoted(shell.ExpandEnvironmentStrings("%ComSpec%")) & " /d /s /c " & _
    Quoted(Quoted(folder & "\start.bat") & arguments & " > " & _
    Quoted(folder & "\launcher.log") & " 2>&1")
result = shell.Run(command, 0, True)
If result <> 0 Then
    MsgBox "The overlay could not start. See launcher.log in:" & vbCrLf & folder, _
        vbExclamation, "Telemetry Overlay"
End If
WScript.Quit result

Function Quoted(value)
    Quoted = Chr(34) & value & Chr(34)
End Function
