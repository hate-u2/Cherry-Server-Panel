@echo off
:: Right-click this file and choose "Run as administrator".
:: Lets other PCs on your home network reach the panel (8080) and the Minecraft server (25565).
netsh advfirewall firewall add rule name="Cherry Server Panel 8080" dir=in action=allow protocol=TCP localport=8080 profile=private
netsh advfirewall firewall add rule name="Minecraft server 25565" dir=in action=allow protocol=TCP localport=25565 profile=private
echo.
echo Done. If your network is set to "Public" in Windows, change it to "Private" in Settings > Network.
pause
