$ErrorActionPreference='Stop'
python -m PyInstaller --onefile --windowed --clean --noconfirm --name WorldSyncSetup --hidden-import pystray._win32 --exclude-module numpy --exclude-module boto3 --exclude-module moto --exclude-module psycopg setup_agent.py
if($LASTEXITCODE){throw 'Build failed'}
$hash=(Get-FileHash dist/WorldSyncSetup.exe -Algorithm SHA256).Hash
"$hash  WorldSyncSetup.exe" | Set-Content dist/SHA256SUMS.txt
