# Creates HandKeys shortcuts on the Desktop and in the Start Menu.
$dir   = Split-Path -Parent $MyInvocation.MyCommand.Path
$shell = New-Object -ComObject WScript.Shell
foreach ($folder in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
    $lnk = $shell.CreateShortcut((Join-Path $folder 'HandKeys.lnk'))
    $lnk.TargetPath       = Join-Path $dir '.venv\Scripts\pythonw.exe'
    $lnk.Arguments        = '"' + (Join-Path $dir 'main.py') + '"'
    $lnk.WorkingDirectory = $dir
    $lnk.IconLocation     = Join-Path $dir 'assets\icon.ico'
    $lnk.Description      = 'Type with your hands'
    $lnk.Save()
}
