param(
    [ValidateSet("flow", "http")]
    [string]$Mode = "flow",
    [string]$InputJson = "",
    [int]$Port = 5000
)

$ProjectRoot = Split-Path -Parent $PSScriptRoot
python "$ProjectRoot/backend/src/main.py" -m $Mode -i $InputJson -p $Port
