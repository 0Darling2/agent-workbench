# 启动 Java 平台后端（阶段 1 / G1）。
# 为什么不用 `mvn spring-boot:run`：本机项目路径含中文（Agent项目），
# spring-boot-maven-plugin fork 子 JVM 时类路径传递损坏 → ClassNotFoundException（实测，见 wiki/01）。
# 绕法：mvn 编译 + 导出依赖类路径 + 直接 java -cp 启动（IDEA 里跑主类同理，不受影响）。
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$env:JAVA_HOME = [Environment]::GetEnvironmentVariable('JAVA_HOME', 'Machine')
Push-Location "$root\platform"
mvn -q compile dependency:build-classpath "-Dmdep.outputFile=target/cp.txt"
$cp = (Get-Content target/cp.txt -Raw).Trim()
& "$env:JAVA_HOME\bin\java.exe" -cp "target/classes;$cp" com.opsintel.platform.PlatformApplication
Pop-Location