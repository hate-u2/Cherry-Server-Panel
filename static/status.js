"use strict";
const $ = selector => document.querySelector(selector);
function duration(seconds) {
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor(seconds % 86400 / 3600);
  const minutes = Math.floor(seconds % 3600 / 60);
  return days ? `${days}d ${hours}h` : hours ? `${hours}h ${minutes}m` : `${minutes}m`;
}
async function refresh() {
  try {
    const response = await fetch("/api/public-status", { cache: "no-store" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Status unavailable");
    $("#name").textContent = data.name;
    $("#stateName").textContent = data.maintenance ? `${data.state} · maintenance` : data.state;
    $("#state").className = `state ${data.state}`;
    $("#players").textContent = `${data.players_online} / ${data.max_players}`;
    $("#version").textContent = data.version || "Unknown";
    $("#uptime").textContent = data.state === "online" ? duration(data.uptime) : "—";
    $("#maintenance").textContent = data.maintenance ? "Active" : "Off";
    $("#updated").textContent = `Updated ${new Date(data.updated * 1000).toLocaleTimeString()}`;
  } catch (error) {
    $("#stateName").textContent = error.message;
    $("#state").className = "state offline";
    $("#updated").textContent = "Status refresh failed";
  }
}
refresh();
setInterval(refresh, 15000);
