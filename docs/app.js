const TYPE_LABELS = {
  SERIES: "مسلسل",
  PROGRAM: "برنامج",
  MOVIE: "فيلم",
};

const PAGE_SIZE = 48;

const state = {
  titles: [],
  updates: [],
  stats: {},
  recentIds: new Set(),
  details: {},
  visibleCount: PAGE_SIZE,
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
  sortFilter: document.getElementById("sortFilter"),
  resultCount: document.getElementById("resultCount"),
  modeBanner: document.getElementById("modeBanner"),
  modal: document.getElementById("detailModal"),
  modalBody: document.getElementById("modalBody"),
  loadMoreBtn: document.getElementById("loadMoreBtn"),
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

const CATALOG_BATCH_SIZE = 4;

async function loadCatalog(onPartial) {
  const manifest = await loadJson("data/catalog/index.json");
  const version = manifest.generated_at || "";
  const shards = manifest.shards || [];
  const titles = [];
  if (!shards.length) return { titles, complete: true };

  const first = await loadJson(catalogUrl(`data/catalog/${shards[0].file}`, version), "default");
  titles.push(...(first.titles || []));
  if (onPartial) onPartial(titles.slice(), shards.length === 1);

  for (let index = 1; index < shards.length; index += CATALOG_BATCH_SIZE) {
    const batch = shards.slice(index, index + CATALOG_BATCH_SIZE);
    const loaded = await Promise.all(
      batch.map((shard) => loadJson(catalogUrl(`data/catalog/${shard.file}`, version), "default"))
    );
    for (const shard of loaded) {
      titles.push(...(shard.titles || []));
    }
    if (onPartial) onPartial(titles.slice(), index + batch.length >= shards.length);
  }
  return { titles, complete: true };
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

function fillSelect(select, values) {
  const current = select.value;
  const first = select.querySelector("option");
  select.innerHTML = "";
  select.appendChild(first);
  [...values].sort((a, b) => a.localeCompare(b, "ar")).forEach((value) => {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value;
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

function matchesSearch(item, query) {
  if (!query) return true;
  const hay = item._search || catalogSearchText(item);
  return hay.includes(query);
}

function filteredTitles() {
  const query = normalizeSearchText(els.searchInput.value);
  const type = els.typeFilter.value;
  const art = els.artFilter.value;
  const recent = els.recentFilter.value;
  const genre = els.genreFilter.value;
  const sort = els.sortFilter.value;

  const items = state.titles.filter((item) => {
    if (!matchesSearch(item, query)) return false;
    if (type !== "all" && item.type !== type) return false;
    if (art === "poster" && !item.has_poster) return false;
    if (art === "logo" && !item.has_logo) return false;
    if (art === "backdrop" && !item.has_backdrop) return false;
    if (art === "missing" && item.artwork_complete) return false;
    if (recent === "recent" && !(item.recent || state.recentIds.has(item.id))) return false;
    if (genre !== "all" && !(displayGenres(item).includes(genre))) return false;
    return true;
  });

  items.sort((a, b) => {
    if (sort === "year_desc") return (b.year || 0) - (a.year || 0);
    if (sort === "year_asc") return (a.year || 9999) - (b.year || 9999);
    if (sort === "recent") return String(b.first_seen || "").localeCompare(String(a.first_seen || ""));
    if (sort === "episodes") return (b.episode_count || 0) - (a.episode_count || 0);
    return titleOf(a).localeCompare(titleOf(b), "ar");
  });
  return items;
}

function badge(text, kind) {
  return `<span class="badge ${kind}">${escapeHtml(text)}</span>`;
}

function renderCatalog() {
  const items = filteredTitles();
  const visible = items.slice(0, state.visibleCount);
  els.resultCount.textContent = `${items.length} نتيجة`;
  if (!items.length) {
    els.catalogGrid.innerHTML = `<p class="empty">لا توجد نتائج مطابقة للبحث أو التصفية الحالية.</p>`;
    if (els.loadMoreBtn) els.loadMoreBtn.hidden = true;
    return;
  }
  els.catalogGrid.innerHTML = visible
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
  if (els.loadMoreBtn) {
    const remaining = items.length - visible.length;
    els.loadMoreBtn.hidden = remaining <= 0;
    els.loadMoreBtn.textContent = remaining > 0 ? `عرض المزيد (${remaining})` : "عرض المزيد";
  }
}

function resetVisibleAndRender() {
  state.visibleCount = PAGE_SIZE;
  renderCatalog();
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
    return state.titles.find((item) => String(item.id) === key) || {};
  }
}

async function openModal(id) {
  const titleId = String(id);
  const item = state.titles.find((entry) => String(entry.id) === titleId);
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

function renderAll() {
  renderStats();
  renderCatalog();
  renderUpdates();
}

async function boot() {
  try {
    const [stats, recent] = await Promise.all([
      loadJson("data/stats.json"),
      loadJson("data/recent.json"),
    ]);
    state.stats = stats || {};
    state.updates = recent.items || recent.updates || [];
    state.recentIds = new Set(
      state.updates.filter((item) => item.kind === "title").map((item) => item.id).filter(Boolean)
    );
    const applyTitles = (titles) => {
      state.titles = titles.map((item) => {
        item._search = catalogSearchText(item);
        return item;
      });
      fillSelect(
        els.genreFilter,
        new Set(state.titles.flatMap((item) => displayGenres(item)).filter(Boolean))
      );
      renderAll();
    };
    const catalog = await loadCatalog((partial) => applyTitles(partial));
    applyTitles(catalog.titles || []);
  } catch (error) {
    els.modeBanner.textContent = error.message;
  }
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
  searchTimer = setTimeout(resetVisibleAndRender, SEARCH_DEBOUNCE_MS);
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
  els.sortFilter,
].forEach((el) => el.addEventListener("change", resetVisibleAndRender));

if (els.loadMoreBtn) {
  els.loadMoreBtn.addEventListener("click", () => {
    state.visibleCount += PAGE_SIZE;
    renderCatalog();
  });
}

boot();
