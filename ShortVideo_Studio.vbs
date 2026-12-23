Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

rootDir = fso.GetParentFolderName(WScript.ScriptFullName)
pythonwExe = rootDir & "\backend\.venv\Scripts\pythonw.exe"
appScript = rootDir & "\desktop_app.py"

If Not fso.FileExists(pythonwExe) Then
    MsgBox "Khong tim thay Python venv tai: " & pythonwExe & vbCrLf & "Vui long cai dat backend\.venv truoc.", 16, "ShortVideo 9:16 Studio"
    WScript.Quit 1
End If

shell.CurrentDirectory = rootDir
shell.Run """" & pythonwExe & """ """ & appScript & """", 0, False
