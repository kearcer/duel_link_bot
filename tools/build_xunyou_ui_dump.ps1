$ErrorActionPreference = 'Stop'
$buildDir = Join-Path $PSScriptRoot '..\build\xunyou-ui-dump'
New-Item -ItemType Directory -Path $buildDir -Force | Out-Null
$r8 = Join-Path $buildDir 'r8-8.7.18.jar'
if (-not (Test-Path -LiteralPath $r8)) {
    Invoke-WebRequest -UseBasicParsing -Uri 'https://dl.google.com/dl/android/maven2/com/android/tools/r8/8.7.18/r8-8.7.18.jar' -OutFile "$r8.download"
    Move-Item -LiteralPath "$r8.download" -Destination $r8
}
& javac --release 8 -d $buildDir "$PSScriptRoot\XunyouUiDump.java"
if ($LASTEXITCODE -ne 0) { throw 'UI snapshot Java compilation failed.' }
& java -cp $r8 com.android.tools.r8.D8 --no-desugaring --min-api 23 --output $buildDir "$buildDir\XunyouUiDump.class"
if ($LASTEXITCODE -ne 0) { throw 'UI snapshot DEX compilation failed.' }
& jar cf "$PSScriptRoot\xunyou-ui-dump.jar" -C $buildDir classes.dex
if ($LASTEXITCODE -ne 0) { throw 'UI snapshot packaging failed.' }
Write-Host 'Built tools\xunyou-ui-dump.jar. Java is not required at runtime.'
