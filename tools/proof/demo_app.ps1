# demo_app.ps1 - a tiny WinForms application for `flow proof --selfcheck` (the driver is tried on it, not on your product).
# WinForms control names become UIA AutomationIds: txtName, chkLoud, btnGreet, lblGreeting. Pure ASCII.
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$form = New-Object System.Windows.Forms.Form
$form.Text = 'Flow Proof Demo'
$form.Name = 'frmDemo'
$form.Width = 380
$form.Height = 220
$form.StartPosition = 'CenterScreen'

$txt = New-Object System.Windows.Forms.TextBox
$txt.Name = 'txtName'; $txt.Left = 12; $txt.Top = 12; $txt.Width = 220

$chk = New-Object System.Windows.Forms.CheckBox
$chk.Name = 'chkLoud'; $chk.Text = 'Loud'; $chk.Left = 12; $chk.Top = 46; $chk.Width = 120

$btn = New-Object System.Windows.Forms.Button
$btn.Name = 'btnGreet'; $btn.Text = 'Greet'; $btn.Left = 12; $btn.Top = 80; $btn.Width = 120

$lbl = New-Object System.Windows.Forms.Label
$lbl.Name = 'lblGreeting'; $lbl.Text = 'Hello'; $lbl.Left = 12; $lbl.Top = 120; $lbl.Width = 320

$btn.Add_Click({
    $t = 'Hello, ' + $txt.Text
    if ($chk.Checked) { $t = $t.ToUpper() }
    $lbl.Text = $t
})

$form.Controls.AddRange(@($txt, $chk, $btn, $lbl))
[void]$form.ShowDialog()
exit 0
