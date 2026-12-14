param([switch]$LAN)
Set-Location $PSScriptRoot
$bind = if ($LAN) { "0.0.0.0" } else { "127.0.0.1" }
python -m streamlit run student_app.py --server.address $bind --server.port 8502 --server.enableStaticServing false
