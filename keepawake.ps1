# Keeps Windows from sleeping while this runs (ES_CONTINUOUS | ES_SYSTEM_REQUIRED). Stop it to undo.
Add-Type -Namespace W -Name P -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint f);'
while ($true) { [W.P]::SetThreadExecutionState(0x80000001) | Out-Null; Start-Sleep -Seconds 60 }
