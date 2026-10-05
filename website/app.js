const elements = {
  connection: document.querySelector("#connection-state"),
  description: document.querySelector("#game-description"),
  footerStatus: document.querySelector("#footer-status"),
  heroDownload: document.querySelector("#hero-download"),
  lastUpdated: document.querySelector("#last-updated"),
  mapCount: document.querySelector("#map-count"),
  mapGrid: document.querySelector("#map-grid"),
  motd: document.querySelector("#motd"),
  networkLabel: document.querySelector("#network-label"),
  onlineCount: document.querySelector("#online-count"),
  releaseCopy: document.querySelector("#release-copy"),
  downloadLink: document.querySelector("#download-link"),
};

function text(value, fallback = "") {
  return typeof value === "string" && value.trim() ? value.trim() : fallback;
}

function mapCard(map) {
  const article = document.createElement("article");
  article.className = "map-card";

  const head = document.createElement("div");
  head.className = "map-card-head";
  const titleWrap = document.createElement("div");
  const style = document.createElement("p");
  style.className = "map-style";
  style.textContent = text(map.style, "Open combat");
  const title = document.createElement("h3");
  title.textContent = text(map.name, "Unknown front");
  titleWrap.append(style, title);
  const population = document.createElement("span");
  population.className = "population";
  const count = Number(map.player_count) || 0;
  population.textContent = `${count} ${count === 1 ? "operator" : "operators"}`;
  head.append(titleWrap, population);

  const description = document.createElement("p");
  description.className = "map-description";
  description.textContent = text(map.description, "Awaiting mission briefing.");

  const meta = document.createElement("div");
  meta.className = "map-meta";
  const size = document.createElement("span");
  size.textContent = `${Number(map.width) || 0} × ${Number(map.height) || 0} meters`;
  meta.append(size);
  for (const domain of Array.isArray(map.domains) ? map.domains : []) {
    const badge = document.createElement("span");
    badge.textContent = domain;
    meta.append(badge);
  }
  article.append(head, description, meta);
  return article;
}

function render(data) {
  elements.description.textContent = text(data.description, elements.description.textContent);
  elements.motd.textContent = text(data.motd, "No message from command.");
  elements.onlineCount.textContent = String(Number(data.online_players) || 0).padStart(2, "0");
  const maps = Array.isArray(data.maps) ? data.maps : [];
  elements.mapCount.textContent = String(maps.length).padStart(2, "0");
  elements.networkLabel.textContent = "Online";
  elements.connection.textContent = "Live";
  elements.connection.classList.add("is-online");
  elements.footerStatus.textContent = "Server online";
  elements.mapGrid.replaceChildren(...maps.map(mapCard));
  elements.mapGrid.setAttribute("aria-busy", "false");
  const updated = new Date(data.updated_at);
  elements.lastUpdated.textContent = Number.isNaN(updated.valueOf())
    ? ""
    : `· updated ${updated.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;

  if (data.download && text(data.download.url)) {
    const version = text(data.download.version, "latest");
    elements.downloadLink.href = data.download.url;
    elements.downloadLink.textContent = `Download v${version}`;
    elements.downloadLink.removeAttribute("aria-disabled");
    elements.downloadLink.classList.remove("is-disabled");
    elements.heroDownload.href = data.download.url;
    elements.releaseCopy.textContent = text(
      data.download.changelog,
      `Latest secure release: version ${version}.`
    );
  } else {
    elements.releaseCopy.textContent = "The next public build is being prepared.";
  }
}

async function refreshStatus() {
  try {
    const response = await fetch("/api/status", { cache: "no-store" });
    if (!response.ok) throw new Error(`status ${response.status}`);
    render(await response.json());
  } catch (error) {
    elements.connection.textContent = "Offline";
    elements.connection.classList.remove("is-online");
    elements.networkLabel.textContent = "Unavailable";
    elements.footerStatus.textContent = "Server unreachable";
    elements.motd.textContent = "The command uplink is temporarily unavailable.";
    elements.mapGrid.setAttribute("aria-busy", "false");
    console.warn("Iron Front status refresh failed", error);
  }
}

refreshStatus();
window.setInterval(refreshStatus, 15000);
