const TYPE_LABELS = {
  SERIES: "مسلسل",
  PROGRAM: "برنامج",
  MOVIE: "فيلم",
};

const PAGE_SIZE = 50;

const state = {
  updates: [],
  stats: {},
  recentIds: new Set(),
  details: {},
  cards: {},
  browse: null,
  searchIndex: null,
  idCache: {},
  cardShardCache: {},
  searchCache: {},
  page: 1,
  pageCount: 1,
  resultCount: 0,
  requestId: 0,
  activeModalId: null,
};

const SEARCH_DEBOUNCE_MS = 200;
let searchTimer = null;

const els = {
  statsGrid: document.getElementById("statsGrid"),
  catalogGrid: document.getElementById("catalogGrid"),
  updatesList: document.getElementById("updatesList"),
  searchInput: document.getElementById("searchInput"),
  typeFilter: document.getElementById("typeFilter"),
  artFilter: document.getElementById("artFilter"),
  recentFilter: document.getElementById("recentFilter"),
  genreFilter: document.getElementById("genreFilter"),
  arabicFilter: document.getElementById("arabicFilter"),
  sortFilter: document.getElementById("sortFilter"),
  resultCount: document.getElementById("resultCount"),
  modeBanner: document.getElementById("modeBanner"),
  modal: document.getElementById("detailModal"),
  modalBody: document.getElementById("modalBody"),
  pager: document.getElementById("pager"),
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function safeHttpUrl(value) {
  const url = String(value ?? "").trim();
  return /^https?:\/\//i.test(url) ? url : "";
}

function normalizeSearchText(value) {
  return String(value ?? "")
    .toLowerCase()
    .normalize("NFKC")
    .replace(/[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]/g, "")
    .replace(/\u0640/g, "")
    .replace(/[أإآٱ]/g, "ا")
    .replace(/ة/g, "ه")
    .replace(/ى/g, "ي")
    .replace(/ؤ/g, "و")
    .replace(/ئ/g, "ي")
    .replace(/\s+/g, " ")
    .trim();
}

function catalogSearchText(item) {
  return normalizeSearchText(
    [item.title_ar, item.title_en, item.id, item.gti, item.year, item.rating, ...(item.genres_ar || []), ...(item.genres || [])]
      .filter(Boolean)
      .join(" ")
  );
}

function catalogUrl(path, version) {
  if (!version) return path;
  return `${path}?v=${encodeURIComponent(version)}`;
}

async function loadJson(path, cache = "no-cache") {
  const response = await fetch(path, { cache });
  if (!response.ok) throw new Error(`تعذر تحميل ${path}`);
  return response.json();
}

function formatDate(value) {
  if (!value) return "غير معروف";
  try {
    return new Intl.DateTimeFormat("ar-SA", {
      dateStyle: "medium",
      timeStyle: "short",
    }).format(new Date(value));
  } catch {
    return value;
  }
}

function titleOf(item) {
  return item.title_ar || item.title_en || "بدون عنوان";
}

function displayGenres(item) {
  const arabic = (item.genres_ar || []).filter(Boolean);
  return arabic.length ? arabic : (item.genres || []);
}

function fillGenreSelect(select, genres) {
  const current = select.value;
  const first = select.querySelector("option");
  select.innerHTML = "";
  select.appendChild(first);
  [...genres].sort((a, b) => String(a.label || "").localeCompare(String(b.label || ""), "ar")).forEach((genre) => {
    const option = document.createElement("option");
    option.value = genre.id;
    option.textContent = genre.label || genre.id;
    select.appendChild(option);
  });
  if ([...select.options].some((option) => option.value === current)) {
    select.value = current;
  }
}

function renderStats() {
  const stats = state.stats || {};
  const cards = [
    ["إجمالي العناوين", stats.total_titles ?? 0],
    ["مسلسلات / برامج / أفلام", `${stats.series ?? 0} / ${stats.programs ?? 0} / ${stats.movies ?? 0}`],
    ["الحلقات", stats.episodes ?? 0],
    ["تغطية البوستر", `${stats.poster_coverage ?? 0} (${stats.poster_coverage_pct ?? 0}%)`],
    ["تغطية الشعار", `${stats.logo_coverage ?? 0} (${stats.logo_coverage_pct ?? 0}%)`],
    ["تغطية الخلفية", `${stats.backdrop_coverage ?? 0} (${stats.backdrop_coverage_pct ?? 0}%)`],
    ["المنطقة المرصودة", stats.observed_region || "غير معروفة"],
    ["العناوين المتاحة", stats.available_titles ?? 0],
  ];
  els.statsGrid.innerHTML = cards
    .map(([label, value]) => `<article class="stat"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></article>`)
    .join("");
  els.modeBanner.textContent = `الفهرس يعمل من صفحات Prime Video العامة. آخر تحديث: ${formatDate(stats.last_updated)}`;
}


function versioned(path) {
  return catalogUrl(path, state.browse && state.browse.generated_at);
}

async function loadCard(titleId) {
  const key = String(titleId);
  if (state.cards[key]) return state.cards[key];
  try {
    const card = await loadJson(versioned(`data/browse/cards/${encodeURIComponent(key)}.json`), "default");
    state.cards[key] = card;
    return card;
  } catch {
    return null;
  }
}

async function loadCards(ids) {
  const cards = await Promise.all(ids.map((id) => loadCard(id)));
  return cards.filter(Boolean);
}

async function loadIdIndex(kind, key) {
  const cacheKey = `${kind}:${key || ""}`;
  if (state.idCache[cacheKey]) return state.idCache[cacheKey];
  const base = key ? `data/browse/ids/${kind}/${encodeURIComponent(key)}` : `data/browse/ids/${kind}`;
  const manifest = await loadJson(versioned(`${base}/index.json`), "default");
  const rows = [];
  for (const shard of manifest.shards || []) {
    const payload = await loadJson(versioned(`${base}/${shard}`), "default");
    const ids = payload.ids || [];
    for (let i = 0; i < ids.length; i += 1) {
      rows.push({
        id: ids[i],
        year: (payload.year || [])[i] || 0,
        seen: (payload.seen || [])[i] || "",
        episodes: (payload.episodes || [])[i] || 0,
        title: (payload.title || [])[i] || "",
      });
    }
  }
  state.idCache[cacheKey] = rows;
  return rows;
}

function activeFilters() {
  const filters = [];
  if (els.typeFilter.value !== "all") filters.push(["type", els.typeFilter.value]);
  if (els.artFilter.value !== "all") filters.push(["art", els.artFilter.value]);
  if (els.recentFilter.value === "recent") filters.push(["recent", ""]);
  if (els.genreFilter.value !== "all") filters.push(["genre", els.genreFilter.value]);
  if (els.arabicFilter && els.arabicFilter.value === "arabic") filters.push(["arabic", ""]);
  return filters;
}

function sortRows(rows, sort) {
  const copy = rows.slice();
  copy.sort((a, b) => {
    if (sort === "year_desc") return (b.year || 0) - (a.year || 0) || String(a.title).localeCompare(String(b.title), "ar");
    if (sort === "year_asc") return (a.year || 9999) - (b.year || 9999) || String(a.title).localeCompare(String(b.title), "ar");
    if (sort === "recent") return String(b.seen || "").localeCompare(String(a.seen || ""));
    if (sort === "episodes") return (b.episodes || 0) - (a.episodes || 0) || String(a.title).localeCompare(String(b.title), "ar");
    return String(a.title || "").localeCompare(String(b.title || ""), "ar");
  });
  return copy;
}

function searchWords(value) {
  return normalizeSearchText(value).match(/[0-9A-Za-z\u0600-\u06FF]+/g) || [];
}

async function loadSearchPrefix(prefix) {
  if (state.searchCache[prefix]) return state.searchCache[prefix];
  const files = ((state.searchIndex || {}).prefixes || {})[prefix] || [];
  const titles = [];
  for (const file of files) {
    const payload = await loadJson(versioned(`data/browse/search/${file}`), "default");
    titles.push(...(payload.titles || []));
  }
  state.searchCache[prefix] = titles;
  return titles;
}

async function searchRows(query) {
  const words = searchWords(query);
  if (!words.length) return null;
  let matched = null;
  for (const word of words) {
    const prefix = word.length >= 2 ? word.slice(0, 2) : word;
    const titles = await loadSearchPrefix(prefix);
    const ids = new Map();
    for (const item of titles) {
      const hayWords = searchWords(`${item.title_ar || ""} ${item.title_en || ""}`);
      if (hayWords.some((candidate) => candidate.startsWith(word))) ids.set(String(item.id), item);
    }
    if (matched === null) matched = ids;
    else {
      for (const id of [...matched.keys()]) {
        if (!ids.has(id)) matched.delete(id);
      }
    }
  }
  return [...(matched || new Map()).values()].map((item) => ({
    id: String(item.id),
    year: item.year || 0,
    seen: "",
    episodes: 0,
    title: item.title_ar || item.title_en || "",
  }));
}

async function resolveRows() {
  const query = els.searchInput.value;
  const filters = activeFilters();
  const sort = els.sortFilter.value;
  let rows = null;
  if (query.trim()) {
    rows = await searchRows(query);
  }
  if (!filters.length && !query.trim() && sort === "title") {
    return null;
  }
  if (!filters.length && !query.trim()) {
    return sortRows(await loadIdIndex("all", ""), sort);
  }
  const lists = [];
  if (rows) {
    if (sort === "recent" || sort === "episodes") {
      const cards = await loadCards(rows.map((row) => row.id));
      rows = cards.map((card) => ({
        id: String(card.id),
        year: card.year || 0,
        seen: card.first_seen || "",
        episodes: card.episode_count || 0,
        title: card.title_ar || card.title_en || "",
      }));
    }
    lists.push(rows);
  }
  for (const [kind, key] of filters) {
    lists.push(await loadIdIndex(kind, key));
  }
  if (!lists.length) return [];
  lists.sort((a, b) => a.length - b.length);
  let current = lists[0];
  for (const next of lists.slice(1)) {
    const allowed = new Set(next.map((row) => row.id));
    const richer = new Map(next.map((row) => [row.id, row]));
    current = current.filter((row) => allowed.has(row.id)).map((row) => richer.get(row.id) || row);
  }
  return sortRows(current, sort);
}

function pagePath() {
  const sort = els.sortFilter.value || "title";
  const filters = activeFilters();
  const query = els.searchInput.value.trim();
  const page = String(state.page).padStart(4, "0");
  if (!query && !filters.length && sort === "title") return `data/browse/pages/title/${page}.json`;
  if (!query && filters.length === 1 && sort === "title") {
    const [kind, key] = filters[0];
    if (kind === "recent" || kind === "arabic") return `data/browse/filters/${kind}/${page}.json`;
    return `data/browse/filters/${kind}/${encodeURIComponent(key)}/${page}.json`;
  }
  return "";
}

function badge(text, kind) {
  return `<span class="badge ${kind}">${escapeHtml(text)}</span>`;
}

function renderCards(items) {
  if (!items.length) {
    els.catalogGrid.innerHTML = `<p class="empty">لا توجد نتائج مطابقة للبحث أو التصفية الحالية.</p>`;
    return;
  }
  els.catalogGrid.innerHTML = items
    .map((item) => {
      const posterUrl = safeHttpUrl(item.poster);
      const posterFallback = safeHttpUrl(item.poster_fallback);
      const logoUrl = safeHttpUrl(item.logo_png || item.logo);
      const logoFallback = safeHttpUrl(item.logo_fallback);
      const poster = posterUrl
        ? `<img class="poster-img" src="${escapeHtml(posterUrl)}"${posterFallback && posterFallback !== posterUrl ? ` data-fallback="${escapeHtml(posterFallback)}"` : ""} alt="بوستر ${escapeHtml(titleOf(item))}" loading="lazy" decoding="async" />`
        : "";
      return `
        <button class="card" type="button" data-id="${escapeHtml(item.id)}">
          <div class="poster">
            ${poster}
            <div class="badges">
              ${badge(TYPE_LABELS[item.type] || item.type, "warn")}
              ${item.ar ? badge("عربي", "ok") : badge("EN", "warn")}
              ${item.has_poster ? badge("بوستر", "ok") : badge("بدون بوستر", "miss")}
              ${item.has_logo ? badge("شعار", "ok") : badge("بدون شعار", "miss")}
              ${item.available === false ? badge("غير متاح", "miss") : ""}
            </div>
          </div>
          <div class="card-body">
            <h3>${escapeHtml(titleOf(item))}</h3>
            <div class="meta">${escapeHtml(item.title_en || "")} ${item.year ? "· " + escapeHtml(item.year) : ""}</div>
            <div class="meta">${escapeHtml(displayGenres(item).slice(0, 2).join("، "))}${item.episode_count ? " · " + escapeHtml(item.episode_count) + " حلقة" : ""}</div>
            <div class="logo-row">${logoUrl ? `<img src="${escapeHtml(logoUrl)}"${logoFallback && logoFallback !== logoUrl ? ` data-fallback="${escapeHtml(logoFallback)}"` : ""} alt="شعار ${escapeHtml(titleOf(item))}" loading="lazy" decoding="async" />` : "<span class='meta'>لا يوجد شعار</span>"}</div>
          </div>
        </button>
      `;
    })
    .join("");
}

function renderPager() {
  if (!els.pager) return;
  if (state.pageCount <= 1) {
    els.pager.innerHTML = "";
    return;
  }
  const buttons = [];
  buttons.push(`<button class="action-btn" type="button" data-page="${state.page - 1}" ${state.page <= 1 ? "disabled" : ""}>السابق</button>`);
  const windowStart = Math.max(1, state.page - 2);
  const windowEnd = Math.min(state.pageCount, windowStart + 4);
  for (let page = windowStart; page <= windowEnd; page += 1) {
    buttons.push(`<button class="action-btn${page === state.page ? " current" : ""}" type="button" data-page="${page}">${page}</button>`);
  }
  buttons.push(`<button class="action-btn" type="button" data-page="${state.page + 1}" ${state.page >= state.pageCount ? "disabled" : ""}>التالي</button>`);
  els.pager.innerHTML = buttons.join("");
}

async function renderCatalog() {
  const requestId = ++state.requestId;
  const direct = pagePath();
  let items = [];
  if (direct) {
    const pageFile = direct;
    try {
      const payload = await loadJson(versioned(pageFile), "default");
      if (requestId !== state.requestId) return;
      items = payload.titles || [];
      if (!items.length && payload.ids) items = await loadCards(payload.ids);
      if (requestId !== state.requestId) return;
      const manifestPath = pageFile.replace(/\/\d+\.json$/, "/index.json");
      const manifest = await loadJson(versioned(manifestPath), "default");
      if (requestId !== state.requestId) return;
      state.resultCount = manifest.count || items.length;
      state.pageCount = manifest.pages || 1;
    } catch (error) {
      if (state.page !== 1) {
        state.page = 1;
        return renderCatalog();
      }
      throw error;
    }
  } else {
    const rows = await resolveRows();
    if (requestId !== state.requestId) return;
    state.resultCount = rows.length;
    state.pageCount = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
    if (state.page > state.pageCount) state.page = state.pageCount;
    const slice = rows.slice((state.page - 1) * PAGE_SIZE, state.page * PAGE_SIZE);
    items = await loadCards(slice.map((row) => row.id));
    if (requestId !== state.requestId) return;
  }
  for (const item of items) state.cards[String(item.id)] = item;
  els.resultCount.textContent = `${state.resultCount} نتيجة`;
  renderCards(items);
  renderPager();
}

function resetPageAndRender() {
  state.page = 1;
  renderCatalog().catch((error) => {
    els.modeBanner.textContent = error.message;
  });
}

function renderAll() {
  renderStats();
  renderUpdates();
  return renderCatalog();
}

async function boot() {
  try {
    const [stats, recent, browse] = await Promise.all([
      loadJson("data/stats.json"),
      loadJson("data/recent.json"),
      loadJson("data/browse/index.json"),
    ]);
    state.stats = stats || {};
    state.updates = recent.items || recent.updates || [];
    state.recentIds = new Set(
      state.updates.filter((item) => item.kind === "title").map((item) => item.id).filter(Boolean)
    );
    state.browse = browse || {};
    state.searchIndex = await loadJson(versioned("data/browse/search/index.json"), "default");
    fillGenreSelect(els.genreFilter, state.browse.genres || []);
    renderStats();
    renderUpdates();
    await renderCatalog();
  } catch (error) {
    els.modeBanner.textContent = error.message;
  }
}

function renderUpdates() {
  if (!state.updates.length) {
    els.updatesList.innerHTML = `<li class="update">لا توجد تحديثات بعد.</li>`;
    return;
  }
  els.updatesList.innerHTML = state.updates
    .slice(0, 30)
    .map(
      (item) => `
      <li class="update">
        <strong>${escapeHtml(item.title_ar || item.title_en || item.id)}</strong>
        <div class="meta">${escapeHtml(item.message_ar || item.kind)} · ${escapeHtml(formatDate(item.detected_at))}</div>
      </li>`
    )
    .join("");
}

function assetBlock(label, url, previewHtml) {
  const safeUrl = safeHttpUrl(url);
  if (!safeUrl) {
    return `<div class="asset-block"><strong>${escapeHtml(label)}</strong><p class="meta">غير متوفر</p></div>`;
  }
  return `
    <div class="asset-block">
      <strong>${escapeHtml(label)}</strong>
      ${previewHtml}
      <div class="asset-actions">
        <button type="button" class="action-btn" data-copy="${escapeHtml(safeUrl)}">نسخ الرابط</button>
        <a class="action-btn" href="${escapeHtml(safeUrl)}" target="_blank" rel="noreferrer">فتح الدقة الكاملة</a>
      </div>
      <p class="meta">${escapeHtml(safeUrl)}</p>
    </div>
  `;
}

function externalLink(url, label) {
  const safeUrl = safeHttpUrl(url);
  if (!safeUrl) return "";
  return `<a class="action-btn" href="${escapeHtml(safeUrl)}" target="_blank" rel="noreferrer">${escapeHtml(label)}</a>`;
}

function peopleLine(people, role) {
  const names = (people || [])
    .filter((person) => person.role === role)
    .map((person) => person.name_ar || person.name_en)
    .filter(Boolean);
  return names.length ? names.join("، ") : "—";
}

async function loadTitleDetails(id) {
  const key = String(id);
  if (state.details[key]) return state.details[key];
  try {
    const details = await loadJson(`data/titles/${encodeURIComponent(key)}.json`);
    state.details[key] = details;
    return details;
  } catch {
    return state.cards[key] || {};
  }
}

async function openModal(id) {
  const titleId = String(id);
  const item = state.cards[titleId] || await loadCard(titleId);
  if (!item) return;
  state.activeModalId = titleId;
  els.modalBody.innerHTML = `<p class="meta">جاري تحميل التفاصيل…</p>`;
  els.modal.showModal();
  const details = await loadTitleDetails(titleId);
  if (state.activeModalId !== titleId) return;
  const seasons = details.seasons || item.seasons || [];
  const seasonsHtml = seasons.length
    ? seasons
        .map((season) => {
          const episodes = season.episodes || [];
          const episodeHtml = episodes.length
            ? `<div class="episodes">${episodes
                .map(
                  (episode) => `
                    <div class="episode">
                      <strong>${escapeHtml(episode.title_ar || ("الحلقة " + (episode.number ?? "")))}</strong>
                      <div class="meta">الموسم ${escapeHtml(season.season_number || "")} · حلقة ${escapeHtml(episode.number ?? "—")}${episode.duration ? " · " + escapeHtml(episode.duration) + " ث" : ""}</div>
                      ${safeHttpUrl(episode.url) ? `<a href="${escapeHtml(safeHttpUrl(episode.url))}" target="_blank" rel="noreferrer">صفحة الحلقة</a>` : ""}
                    </div>`
                )
                .join("")}</div>`
            : `<p class="meta">${escapeHtml(season.episode_count || 0)} حلقة${season.episodes_partial ? " · القائمة جزئية من صفحة الموسم" : ""}</p>`;
          return `<h3 class="season-title">الموسم ${escapeHtml(season.season_number || "")} ${escapeHtml(season.title_ar || "")}</h3>${episodeHtml}`;
        })
        .join("")
    : `<p class="meta">${item.type === "MOVIE" ? "هذا عنوان فيلم بلا مواسم." : "لا توجد مواسم مفهرسة بعد."}</p>`;

  const posterUrl = safeHttpUrl(item.poster) || safeHttpUrl(item.poster_fallback);
  const logoUrl = safeHttpUrl(item.logo_png || item.logo) || safeHttpUrl(item.logo_fallback);
  const backdropUrl = safeHttpUrl(item.backdrop) || safeHttpUrl(item.backdrop_fallback);
  els.modalBody.innerHTML = `
    <div class="detail-hero">
      ${posterUrl ? `<img class="detail-poster" src="${escapeHtml(posterUrl)}" alt="بوستر ${escapeHtml(titleOf(item))}" />` : `<div class="detail-poster"></div>`}
      <div>
        <h2>${escapeHtml(titleOf(item))}</h2>
        <p class="meta">${escapeHtml(item.title_en || "")} ${item.year ? "· " + escapeHtml(item.year) : ""} · ${escapeHtml(TYPE_LABELS[item.type] || item.type)}</p>
        <p>${escapeHtml(details.description_ar || details.description_en || "لا يوجد وصف.")}</p>
        <div class="meta-grid">
          <div><strong>التصنيف</strong><div class="meta">${escapeHtml(displayGenres(item).join("، ") || "—")}</div></div>
          <div><strong>طاقم العمل</strong><div class="meta">${escapeHtml(peopleLine(details.people, "cast"))}</div></div>
          <div><strong>الإخراج</strong><div class="meta">${escapeHtml(peopleLine(details.people, "director"))}</div></div>
          <div><strong>التقييم</strong><div class="meta">${escapeHtml(item.rating || "—")}${item.imdb_score ? " · IMDb " + escapeHtml(item.imdb_score) : ""}</div></div>
        </div>
        <div class="asset-actions">
          ${externalLink(item.primevideo_url, "صفحة Prime Video")}
        </div>
      </div>
    </div>
    ${assetBlock("البوستر العمودي", posterUrl, posterUrl ? `<div class="detail-poster-wrap"><img class="detail-poster" src="${escapeHtml(posterUrl)}" alt="" /></div>` : "")}
    ${assetBlock("الشعار", logoUrl, logoUrl ? `<div class="logo-row logo-row-lg"><img src="${escapeHtml(logoUrl)}" alt="" /></div>` : "")}
    ${assetBlock("الخلفية الأفقية", backdropUrl, backdropUrl ? `<div class="backdrop-box"><img src="${escapeHtml(backdropUrl)}" alt="" /></div>` : "")}
    <div class="asset-block">
      <strong>المواسم والحلقات</strong>
      ${seasonsHtml}
    </div>
  `;
}


els.catalogGrid.addEventListener(
  "error",
  (event) => {
    const img = event.target;
    if (!(img instanceof HTMLImageElement)) return;
    const fallback = img.getAttribute("data-fallback");
    if (fallback && img.src !== fallback) {
      img.removeAttribute("data-fallback");
      img.src = fallback;
    }
  },
  true
);

els.catalogGrid.addEventListener("click", (event) => {
  const card = event.target.closest("[data-id]");
  if (card) openModal(card.getAttribute("data-id"));
});

els.modalBody.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-copy]");
  if (!button) return;
  const value = button.getAttribute("data-copy");
  try {
    await navigator.clipboard.writeText(value);
    button.textContent = "تم النسخ";
    setTimeout(() => {
      button.textContent = "نسخ الرابط";
    }, 1200);
  } catch {
    button.textContent = "تعذر النسخ";
  }
});

els.searchInput.addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(resetPageAndRender, SEARCH_DEBOUNCE_MS);
});

els.modal.addEventListener("click", (event) => {
  if (event.target === els.modal) {
    els.modal.close();
  }
});

els.modal.addEventListener("close", () => {
  state.activeModalId = null;
});
[
  els.typeFilter,
  els.artFilter,
  els.recentFilter,
  els.genreFilter,
  els.arabicFilter,
  els.sortFilter,
].forEach((el) => el && el.addEventListener("change", resetPageAndRender));

if (els.pager) {
  els.pager.addEventListener("click", (event) => {
    const button = event.target.closest("[data-page]");
    if (!button || button.disabled) return;
    const page = Number(button.getAttribute("data-page"));
    if (!page || page === state.page) return;
    state.page = page;
    renderCatalog().catch((error) => {
      els.modeBanner.textContent = error.message;
    });
    els.catalogGrid.scrollIntoView({ behavior: "smooth", block: "start" });
  });
}

boot();
