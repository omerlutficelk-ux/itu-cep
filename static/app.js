const LOCAL_CACHE_KEY = "itu_cep_state_v3";

const state = {
  activeTab: "yemekhane",
  selectedMeal: new Date().getHours() >= 15 ? "aksam" : "ogle",
  gradeEra: "current", // "current" | "past"
  gradeSource: "obs",  // "obs" | "ninova"
  showUngradedCourses: false,
  selectedPastSemId: null,
  expandedPastCourses: {},
  profile: null,
  menuByDate: {},
  foodDetails: {},
  grades: null,
  pastSemesters: {},
  halisaha: null,
  settings: null,
  vapidPublicKey: "",
  swRegistration: null,
  renderedHashes: {},
};

const TAB_TITLES = {
  yemekhane: "Ana Ekran",
  grades: "Notlarım",
  halisaha: "Halı Saha",
  settings: "Ayarlar",
};

function saveLocalCache() {
  try {
    localStorage.setItem(
      LOCAL_CACHE_KEY,
      JSON.stringify({
        profile: state.profile,
        menuByDate: state.menuByDate,
        foodDetails: state.foodDetails,
        grades: state.grades,
        pastSemesters: state.pastSemesters,
        halisaha: state.halisaha,
        settings: state.settings,
      })
    );
  } catch (_) {}
}

function hydrateLocalCache() {
  try {
    const raw = localStorage.getItem(LOCAL_CACHE_KEY);
    if (!raw) return false;
    const parsed = JSON.parse(raw);
    if (parsed.profile) state.profile = parsed.profile;
    if (parsed.menuByDate) state.menuByDate = parsed.menuByDate;
    if (parsed.foodDetails) state.foodDetails = parsed.foodDetails;
    if (parsed.grades) state.grades = parsed.grades;
    if (parsed.pastSemesters) state.pastSemesters = parsed.pastSemesters;
    if (parsed.halisaha) state.halisaha = parsed.halisaha;
    if (parsed.settings) {
      state.settings = parsed.settings;
      state.vapidPublicKey = parsed.settings.vapid_public_key || "";
    }
    return true;
  } catch (_) {
    return false;
  }
}

function showToast(msg, duration = 3000) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), duration);
}

async function apiFetch(path, options = {}) {
  const headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
  const savedToken = localStorage.getItem("itu_cep_token");
  if (savedToken) {
    headers["X-App-Token"] = savedToken;
  }
  const resp = await fetch(path, { ...options, headers });
  if (resp.status === 401) {
    document.getElementById("lock-screen").classList.remove("hidden");
    throw new Error("Oturum kilidi açık değil.");
  }
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || data.error || "İstek başarısız oldu.");
  }
  return data;
}

function formatTimeAgo(isoStr) {
  if (!isoStr) return "Henüz kontrol edilmedi";
  const dt = new Date(isoStr);
  if (isNaN(dt.getTime())) return isoStr;
  const diffSec = Math.max(0, Math.floor((Date.now() - dt.getTime()) / 1000));
  if (diffSec < 60) return "Az önce güncellendi";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} dk önce`;
  return dt.toLocaleString("tr-TR", { hour: "2-digit", minute: "2-digit", day: "2-digit", month: "short" });
}

function todayIsoLocal() {
  const d = new Date();
  const off = d.getTimezoneOffset();
  const local = new Date(d.getTime() - off * 60000);
  return local.toISOString().slice(0, 10);
}

function shiftIsoDate(iso, deltaDays) {
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d + deltaDays);
  const yy = dt.getFullYear();
  const mm = String(dt.getMonth() + 1).padStart(2, "0");
  const dd = String(dt.getDate()).padStart(2, "0");
  return `${yy}-${mm}-${dd}`;
}

function letterBadgeClass(letter) {
  const g = String(letter || "").trim().toUpperCase();
  if (["AA", "BA+", "BA", "BB+"].includes(g)) return "letter-high";
  if (["BB", "CB+", "CB", "CC+", "CC"].includes(g)) return "letter-mid";
  if (["DC+", "DC", "DD+", "DD", "FF", "VF"].includes(g)) return "letter-low";
  return "letter-neutral";
}

/* ---------------- 0ms Tab Navigation ---------------- */

function switchTab(tabName) {
  if (!TAB_TITLES[tabName] || state.activeTab === tabName) return;
  state.activeTab = tabName;
  document.getElementById("page-title").textContent = TAB_TITLES[tabName];

  document.querySelectorAll(".tab-view.active").forEach((el) => el.classList.remove("active"));
  document.getElementById(`tab-${tabName}`).classList.add("active");

  document.querySelectorAll(".tab-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });

  if (tabName === "grades" && state.grades && state.grades.snapshot) {
    document.getElementById("grades-last-checked").textContent = formatTimeAgo(state.grades.snapshot.last_checked);
  } else if (tabName === "halisaha" && state.halisaha && state.halisaha.status) {
    document.getElementById("hali-last-checked").textContent = formatTimeAgo(state.halisaha.status.last_checked);
  }
}

window.switchTab = switchTab;

/* ---------------- Single-Shot Bootstrap Sync ---------------- */

async function syncAllTabsInBackground() {
  const dateInput = document.getElementById("menu-date-input");
  const targetDate = dateInput.value || todayIsoLocal();
  try {
    const boot = await apiFetch(`/api/bootstrap?date=${encodeURIComponent(targetDate)}`);
    if (boot.profile) {
      state.profile = boot.profile;
      renderProfileCard();
      // If profile hasn't been fetched on server yet, trigger background warm once
      if (!boot.profile.full_name && !boot.profile.balance && boot.settings && boot.settings.has_credentials) {
        refreshProfileBalance(false);
      }
    }
    if (boot.yemekhane) {
      state.menuByDate[targetDate] = boot.yemekhane;
      renderMenu();
    }
    if (boot.grades) {
      state.grades = boot.grades;
      renderGrades();
    }
    if (boot.halisaha) {
      state.halisaha = boot.halisaha;
      renderHalisaha();
    }
    if (boot.settings) {
      state.settings = boot.settings;
      state.vapidPublicKey = boot.settings.vapid_public_key || "";
      renderSettings();
    }
    saveLocalCache();
  } catch (err) {
    console.warn("Background bootstrap sync failed:", err);
  }
}

/* ---------------- Profile & Digital Wallet Card ---------------- */

function getInitials(fullName) {
  const parts = String(fullName || "").trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return "İTÜ";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

function renderProfileCard() {
  const p = state.profile || {};
  const nameEl = document.getElementById("student-name");
  const deptEl = document.getElementById("student-dept");
  const badgesEl = document.getElementById("student-badges");
  const balEl = document.getElementById("student-balance");
  const maskEl = document.getElementById("student-card-no");
  const initEl = document.getElementById("student-initials");
  const imgEl = document.getElementById("student-photo-img");

  nameEl.textContent = p.full_name || (state.settings && state.settings.username) || "İTÜ Öğrencisi";
  deptEl.textContent = p.department || p.faculty || "İTÜ Kampüs Kart";
  initEl.textContent = getInitials(p.full_name);

  const chips = [];
  if (p.class_year) chips.push(`<span class="meta-chip">${escapeHtml(p.class_year)}</span>`);
  if (p.gano) chips.push(`<span class="meta-chip gold">GANO ${escapeHtml(p.gano)}</span>`);
  badgesEl.innerHTML = chips.join("");

  maskEl.textContent = p.card_no ? `• ${p.card_no}` : "";

  if (p.balance) {
    balEl.textContent = p.balance;
    const numVal = parseFloat(String(p.balance).replace(".", "").replace(",", "."));
    balEl.classList.toggle("low", !isNaN(numVal) && numVal < 35);
  } else {
    balEl.textContent = "— ₺";
    balEl.classList.remove("low");
  }

  // Load official student photo if available
  const savedToken = localStorage.getItem("itu_cep_token") || "";
  const photoUrl = `/api/profile/photo${savedToken ? `?token=${encodeURIComponent(savedToken)}` : ""}`;
  if (p.has_photo || (state.settings && state.settings.has_credentials)) {
    if (imgEl.dataset.loadedSrc !== photoUrl) {
      imgEl.dataset.loadedSrc = photoUrl;
      imgEl.onload = () => {
        imgEl.classList.remove("hidden");
        initEl.classList.add("hidden");
      };
      imgEl.onerror = () => {
        imgEl.classList.add("hidden");
        initEl.classList.remove("hidden");
      };
      imgEl.src = photoUrl;
    }
  }
}

async function refreshProfileBalance(showFeedback = true) {
  const btn = document.getElementById("refresh-balance-btn");
  btn.disabled = true;
  try {
    const res = await apiFetch("/api/profile/refresh", { method: "POST" });
    if (res.ok && res.profile) {
      state.profile = res.profile;
      saveLocalCache();
      renderProfileCard();
      if (showFeedback) showToast("Kart bakiyesi ve profil güncellendi.");
    }
  } catch (err) {
    if (showFeedback) showToast(err.message);
  } finally {
    btn.disabled = false;
  }
}

/* ---------------- Yemekhane ---------------- */

async function loadMenu(forceRefresh = false) {
  const dateInput = document.getElementById("menu-date-input");
  const iso = dateInput.value || todayIsoLocal();
  dateInput.value = iso;

  if (!forceRefresh && state.menuByDate[iso]) {
    renderMenu();
    return;
  }

  const container = document.getElementById("menu-container");
  if (!state.menuByDate[iso]) {
    container.innerHTML = `<div class="skeleton-card"></div><div class="skeleton-card"></div>`;
  }

  try {
    const data = await apiFetch(`/api/yemekhane?date=${encodeURIComponent(iso)}&refresh=${forceRefresh}`);
    state.menuByDate[iso] = data;
    saveLocalCache();
    renderMenu();
  } catch (err) {
    if (!state.menuByDate[iso]) {
      container.innerHTML = `<div class="empty-box">${escapeHtml(err.message)}</div>`;
    }
  }
}

function setMealSegment(meal, shouldRender = true) {
  state.selectedMeal = meal;
  document.querySelectorAll("#tab-yemekhane .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.meal === meal);
  });
  if (shouldRender) renderMenu();
}

function renderMenu() {
  const container = document.getElementById("menu-container");
  const iso = document.getElementById("menu-date-input").value || todayIsoLocal();
  const menuData = state.menuByDate[iso];
  if (!menuData) return;

  const block = menuData[state.selectedMeal];
  const hash = JSON.stringify({ iso, meal: state.selectedMeal, items: block && block.items });
  if (state.renderedHashes.menu === hash) return;
  state.renderedHashes.menu = hash;

  if (!block || !block.items || block.items.length === 0) {
    container.innerHTML = `<div class="empty-box">Seçilen tarih ve öğün için yayınlanmış yemek menüsü bulunamadı.</div>`;
    return;
  }

  container.innerHTML = block.items
    .map(
      (item) => `
      <div class="meal-card" data-food-id="${escapeAttr(item.food_id || "")}" data-food-name="${escapeAttr(item.name)}">
        <div>
          <div class="meal-category">${escapeHtml(item.category)}</div>
          <div class="meal-name">${escapeHtml(item.name)}</div>
        </div>
        <div class="meal-badges">
          ${item.has_allergen ? `<span class="allergen-tag">Alerjen</span>` : ""}
          ${item.food_id ? `<span class="chip-btn">Besin</span>` : ""}
        </div>
      </div>
    `
    )
    .join("");
}

async function openFoodModal(foodId, foodName) {
  const modal = document.getElementById("food-modal");
  const title = document.getElementById("modal-food-title");
  const body = document.getElementById("modal-food-body");
  title.textContent = foodName;
  modal.classList.remove("hidden");

  if (state.foodDetails[foodId]) {
    renderFoodDetailsBody(body, state.foodDetails[foodId]);
    return;
  }

  body.innerHTML = `<p class="muted-text">Besin değerleri yükleniyor...</p>`;
  try {
    const details = await apiFetch(`/api/yemekhane/detay/${encodeURIComponent(foodId)}`);
    state.foodDetails[foodId] = details;
    saveLocalCache();
    renderFoodDetailsBody(body, details);
  } catch (err) {
    body.innerHTML = `<p class="muted-text">Detay alınamadı: ${escapeHtml(err.message)}</p>`;
  }
}

function renderFoodDetailsBody(body, details) {
  let html = "";
  if (details.allergens && details.allergens.length > 0) {
    html += `<div class="callout-card warning"><h3>Alerjen İçeriği</h3><p>${details.allergens.map(escapeHtml).join(", ")}</p></div>`;
  }
  if (details.nutrients && details.nutrients.length > 0) {
    html += details.nutrients
      .map((n) => `<div class="nutrient-row"><span>${escapeHtml(n.label)}</span><strong>${escapeHtml(n.value)}</strong></div>`)
      .join("");
  } else {
    html += `<p class="muted-text">Bu yemek için detaylı besin tablosu girilmemiş.</p>`;
  }
  body.innerHTML = html;
}

/* ---------------- Redesigned Notlarım (Separated ÖBS/Ninova + Past Semesters) ---------------- */

function setGradeEra(era) {
  state.gradeEra = era;
  document.querySelectorAll("#grades-era-control .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.era === era);
  });
  document.getElementById("grades-current-pane").classList.toggle("hidden", era !== "current");
  document.getElementById("grades-past-pane").classList.toggle("hidden", era !== "past");

  if (era === "past") {
    renderPastSemestersBar();
  }
}

function setGradeSource(src) {
  state.gradeSource = src;
  state.showUngradedCourses = false;
  document.querySelectorAll("#grade-source-pills .source-pill").forEach((b) => {
    b.classList.toggle("active", b.dataset.source === src);
  });
  state.renderedHashes.grades = "";
  renderGrades();
}

function renderGrades() {
  if (!state.grades) return;
  document.getElementById("grades-no-creds").classList.toggle("hidden", Boolean(state.grades.has_credentials));
  const snap = state.grades.snapshot || {};
  const cleanSem = String(snap.semester_name || "Aktif Dönem").replace(" - ", " ").replace(" Dönemi", "");
  document.getElementById("grades-semester-label").textContent = cleanSem;
  document.getElementById("grades-last-checked").textContent = formatTimeAgo(snap.last_checked);

  const courses = snap.courses || [];

  // Calculate entered grade counts separately for ÖBS vs Ninova
  let obsTotal = 0;
  let ninTotal = 0;
  courses.forEach((c) => {
    if (c.letter_grade) obsTotal += 1;
    (c.obs_items || []).forEach((i) => {
      if (i.has_grade) obsTotal += 1;
    });
    (c.ninova_items || []).forEach((i) => {
      if (i.has_grade && !i.is_summary) ninTotal += 1;
    });
  });
  document.getElementById("obs-count-badge").textContent = String(obsTotal);
  document.getElementById("ninova-count-badge").textContent = String(ninTotal);

  const hash = JSON.stringify({
    src: state.gradeSource,
    showUngraded: state.showUngradedCourses,
    courses,
  });
  if (state.renderedHashes.grades === hash) return;
  state.renderedHashes.grades = hash;

  const listEl = document.getElementById("grades-list");
  if (courses.length === 0) {
    listEl.innerHTML = `<div class="empty-box">Henüz ders verisi yok. <strong>"Kontrol Et"</strong> butonuna dokunarak çekebilirsin.</div>`;
    return;
  }

  const isObs = state.gradeSource === "obs";
  const activeCards = [];
  const ungradedCards = [];

  courses.forEach((c) => {
    const items = isObs ? (c.obs_items || []) : (c.ninova_items || []);
    const entered = items.filter((it) => it.has_grade);
    const pending = items.filter((it) => !it.has_grade);
    const hasLetter = isObs && Boolean(c.letter_grade);

    if (entered.length === 0 && !hasLetter) {
      ungradedCards.push({ course: c, pending });
      return;
    }

    const rowsHtml = entered
      .map((it) => {
        const metaParts = [];
        if (isObs) {
          if (it.weight) metaParts.push(`%${it.weight}`);
          if (it.average) metaParts.push(`Sınıf Ort: ${it.average}`);
          if (it.rank && it.student_count) metaParts.push(`Sıra: ${it.rank}/${it.student_count}`);
        } else if (it.description) {
          metaParts.push(it.description);
        }
        return `
          <div class="grade-row">
            <div>
              <div class="grade-item-title">${escapeHtml(it.name)}</div>
              ${metaParts.length ? `<div class="grade-item-meta">${escapeHtml(metaParts.join(" • "))}</div>` : ""}
            </div>
            <div class="grade-score">${escapeHtml(it.grade)}</div>
          </div>
        `;
      })
      .join("");

    const pendingPills = pending.length
      ? `<div class="pending-pills-wrap">${pending
          .map((p) => `<span class="pending-mini-pill">${escapeHtml(p.name)}${p.weight ? ` (%${escapeHtml(p.weight)})` : ""}: Bekleniyor</span>`)
          .join("")}</div>`
      : "";

    activeCards.push(`
      <div class="course-card">
        <div class="course-header">
          <div>
            <div class="course-code">${escapeHtml(c.code)}${c.crn ? `<span class="course-crn">CRN ${escapeHtml(c.crn)}</span>` : ""}</div>
            <div class="course-title">${escapeHtml(c.title)}</div>
          </div>
          ${hasLetter ? `<span class="letter-pill ${letterBadgeClass(c.letter_grade)}">${escapeHtml(c.letter_grade)}</span>` : ""}
        </div>
        ${rowsHtml ? `<div class="grade-table">${rowsHtml}</div>` : ""}
        ${pendingPills}
      </div>
    `);
  });

  let html = "";
  if (activeCards.length > 0) {
    html += activeCards.join("");
  } else {
    html += `<div class="empty-box">Bu dönemde <strong>${isObs ? "ÖBS" : "Ninova"}</strong> üzerinde henüz açıklanmış bir sınav/ödev notu görünmüyor.</div>`;
  }

  if (ungradedCards.length > 0) {
    html += `
      <button type="button" id="toggle-ungraded-btn" class="ungraded-accordion-btn">
        <span>Henüz not girilmeyen dersler (${ungradedCards.length})</span>
        <span>${state.showUngradedCourses ? "Gizle ▴" : "Göster ▾"}</span>
      </button>
    `;
    if (state.showUngradedCourses) {
      html += ungradedCards
        .map(({ course, pending }) => {
          const pills = pending.length
            ? `<div class="pending-pills-wrap">${pending
                .map((p) => `<span class="pending-mini-pill">${escapeHtml(p.name)}${p.weight ? ` (%${escapeHtml(p.weight)})` : ""}</span>`)
                .join("")}</div>`
            : `<div class="muted-text" style="margin-top:6px;">Değerlendirme ölçütü girilmemiş.</div>`;
          return `
            <div class="course-card" style="opacity:0.82;">
              <div class="course-code">${escapeHtml(course.code)}${course.crn ? `<span class="course-crn">CRN ${escapeHtml(course.crn)}</span>` : ""}</div>
              <div class="course-title">${escapeHtml(course.title)}</div>
              ${pills}
            </div>
          `;
        })
        .join("");
    }
  }

  listEl.innerHTML = html;
  const toggleBtn = document.getElementById("toggle-ungraded-btn");
  if (toggleBtn) {
    toggleBtn.addEventListener("click", () => {
      state.showUngradedCourses = !state.showUngradedCourses;
      renderGrades();
    });
  }

  if (state.gradeEra === "past") {
    renderPastSemestersBar();
  }
}

/* ---------------- Past Semesters (Önceki Dönemler) ---------------- */

function renderPastSemestersBar() {
  const chipsEl = document.getElementById("past-semester-chips");
  const allSems = (state.grades && state.grades.semesters) || [];
  const pastSems = allSems.filter((s) => !s.is_current);

  if (!pastSems.length) {
    chipsEl.innerHTML = "";
    document.getElementById("past-semester-stats").classList.add("hidden");
    document.getElementById("past-grades-list").innerHTML = `<div class="empty-box">Önceki dönem listesini yüklemek için <strong>Aktif Dönem -> Kontrol Et</strong> butonuna bir kez dokun.</div>`;
    return;
  }

  if (!state.selectedPastSemId || !pastSems.some((s) => s.id === state.selectedPastSemId)) {
    state.selectedPastSemId = pastSems[0].id;
  }

  chipsEl.innerHTML = pastSems
    .map(
      (s) => `
      <button type="button" class="sem-chip ${s.id === state.selectedPastSemId ? "active" : ""}" data-sem-id="${s.id}">
        ${escapeHtml(s.name)}
      </button>
    `
    )
    .join("");

  const activeMeta = pastSems.find((s) => s.id === state.selectedPastSemId);
  const statsBox = document.getElementById("past-semester-stats");
  if (activeMeta && (activeMeta.yano || activeMeta.gano || activeMeta.credit)) {
    statsBox.classList.remove("hidden");
    document.getElementById("past-stat-yano").textContent = activeMeta.yano || "—";
    document.getElementById("past-stat-gano").textContent = activeMeta.gano || "—";
    document.getElementById("past-stat-credit").textContent = activeMeta.credit ? `${activeMeta.credit} Kr` : "—";
  } else {
    statsBox.classList.add("hidden");
  }

  loadPastSemesterDetail(state.selectedPastSemId);
}

async function loadPastSemesterDetail(semId) {
  const listEl = document.getElementById("past-grades-list");
  if (state.pastSemesters[semId]) {
    renderPastSemesterCourses(state.pastSemesters[semId]);
    return;
  }

  listEl.innerHTML = `<div class="skeleton-card"></div><div class="skeleton-card"></div>`;
  try {
    const res = await apiFetch(`/api/grades/semester/${semId}`);
    if (res.ok && res.detail) {
      state.pastSemesters[semId] = res.detail;
      saveLocalCache();
      if (state.selectedPastSemId === semId) {
        renderPastSemesterCourses(res.detail);
      }
    }
  } catch (err) {
    listEl.innerHTML = `<div class="empty-box">${escapeHtml(err.message)}</div>`;
  }
}

function renderPastSemesterCourses(detail) {
  const listEl = document.getElementById("past-grades-list");
  const courses = (detail && detail.courses) || [];
  if (!courses.length) {
    listEl.innerHTML = `<div class="empty-box">Bu döneme ait kayıtlı ders bulunamadı.</div>`;
    return;
  }

  listEl.innerHTML = courses
    .map((c) => {
      const key = `${detail.semester.id}_${c.crn || c.code}`;
      const hasDetails = (c.obs_items || []).length > 0;
      const expanded = Boolean(state.expandedPastCourses[key]);
      const rowsHtml =
        hasDetails && expanded
          ? `<div class="grade-table">${c.obs_items
              .map((it) => {
                const meta = [];
                if (it.weight) meta.push(`%${it.weight}`);
                if (it.average) meta.push(`Ort: ${it.average}`);
                if (it.rank && it.student_count) meta.push(`Sıra: ${it.rank}/${it.student_count}`);
                return `
                  <div class="grade-row">
                    <div>
                      <div class="grade-item-title">${escapeHtml(it.name)}</div>
                      ${meta.length ? `<div class="grade-item-meta">${escapeHtml(meta.join(" • "))}</div>` : ""}
                    </div>
                    <div class="grade-score">${escapeHtml(it.grade)}</div>
                  </div>
                `;
              })
              .join("")}</div>`
          : "";

      return `
        <div class="course-card ${hasDetails ? "past-course-card" : ""}" data-past-key="${escapeAttr(key)}">
          <div class="course-header">
            <div>
              <div class="course-code">${escapeHtml(c.code)}${c.crn ? `<span class="course-crn">CRN ${escapeHtml(c.crn)}</span>` : ""}</div>
              <div class="course-title">${escapeHtml(c.title)}</div>
              ${hasDetails ? `<div class="expand-hint">${expanded ? "Sınav detaylarını gizle ▴" : `${c.obs_items.length} sınav/ödev detayı ▾`}</div>` : ""}
            </div>
            <span class="letter-pill ${letterBadgeClass(c.letter_grade)}">${escapeHtml(c.letter_grade || "—")}</span>
          </div>
          ${rowsHtml}
        </div>
      `;
    })
    .join("");
}

/* ---------------- Ayazağa Halı Saha ---------------- */

function initHourSelects() {
  const startSel = document.getElementById("hali-start-hour");
  const endSel = document.getElementById("hali-end-hour");
  let sHtml = "";
  let eHtml = "";
  for (let h = 8; h <= 23; h++) {
    sHtml += `<option value="${h}">${String(h).padStart(2, "0")}:00</option>`;
  }
  for (let h = 9; h <= 24; h++) {
    eHtml += `<option value="${h}">${String(h).padStart(2, "0")}:00</option>`;
  }
  startSel.innerHTML = sHtml;
  endSel.innerHTML = eHtml;
  startSel.value = "18";
  endSel.value = "23";
}

function renderHalisaha() {
  if (!state.halisaha) return;
  document.getElementById("hali-no-creds").classList.toggle("hidden", Boolean(state.halisaha.has_credentials));

  const cfg = state.halisaha.config || {};
  document.getElementById("hali-enabled-toggle").checked = Boolean(cfg.enabled);
  if (cfg.start_hour !== undefined) document.getElementById("hali-start-hour").value = String(cfg.start_hour);
  if (cfg.end_hour !== undefined) document.getElementById("hali-end-hour").value = String(cfg.end_hour);

  const activeDays = new Set(cfg.days || []);
  document.querySelectorAll(".day-pill").forEach((btn) => {
    btn.classList.toggle("active", activeDays.has(Number(btn.dataset.day)));
  });

  renderHalisahaStatus(state.halisaha.status);
}

function renderHalisahaStatus(st) {
  const sub = document.getElementById("hali-last-checked");
  const box = document.getElementById("hali-slots-container");
  sub.textContent = formatTimeAgo(st && st.last_checked);

  const hash = JSON.stringify(st || {});
  if (state.renderedHashes.halisaha === hash) return;
  state.renderedHashes.halisaha = hash;

  if (!st || !st.last_checked) {
    box.innerHTML = `<div class="empty-box">Henüz tarama yapılmadı. Hemen kontrol etmek için <strong>"Şimdi Tara"</strong> butonuna dokunabilirsin.</div>`;
    return;
  }

  if (st.ok === false && st.error) {
    box.innerHTML = `<div class="callout-card warning"><h3>Bağlantı Durumu</h3><p>${escapeHtml(st.error)}</p></div>`;
    return;
  }

  const matching = st.matching_open || [];
  if (matching.length === 0) {
    const totalOther = (st.all_open || []).length;
    box.innerHTML = `
      <div class="empty-box">
        Seçtiğin gün ve saat aralığında şu an boş saha görünmüyor.<br/>
        <span class="muted-text">(Taranan seans: ${st.total_slots_seen || 0} • Filtre dışı boş: ${totalOther})</span><br/>
        Kontenjan açıldığı saniye bildirim düşecek.
      </div>
    `;
    return;
  }

  box.innerHTML = matching
    .map(
      (s) => `
      <div class="slot-card">
        <div>
          <div class="slot-time">${escapeHtml(s.time)} ${s.price ? `<span class="muted-text">• ${escapeHtml(s.price)}</span>` : ""}</div>
          <div class="slot-date">${escapeHtml(s.day_name)} • ${escapeHtml(s.date)}</div>
        </div>
        <a href="${escapeAttr(s.url || st.portal_url)}" target="_blank" rel="noopener" class="btn-gold" style="text-decoration:none;padding:9px 13px;font-size:13px;">
          Rezerve Et ↗
        </a>
      </div>
    `
    )
    .join("");
}

/* ---------------- Settings & Push ---------------- */

function isStandaloneIOS() {
  return window.navigator.standalone === true || window.matchMedia("(display-mode: standalone)").matches;
}

function urlBase64ToUint8Array(base64String) {
  const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
  const rawData = window.atob(base64);
  const outputArray = new Uint8Array(rawData.length);
  for (let i = 0; i < rawData.length; ++i) {
    outputArray[i] = rawData.charCodeAt(i);
  }
  return outputArray;
}

async function loadSettings() {
  try {
    const data = await apiFetch("/api/settings");
    state.settings = data;
    state.vapidPublicKey = data.vapid_public_key || "";
    saveLocalCache();
    renderSettings();
  } catch (err) {
    showToast(err.message);
  }
}

function renderSettings() {
  const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent);
  document.getElementById("ios-install-guide").classList.toggle("hidden", !(isIOS && !isStandaloneIOS()));
  if (!state.settings) return;

  const data = state.settings;
  const badge = document.getElementById("cred-badge");
  if (data.has_credentials) {
    badge.textContent = `Bağlı: ${data.username}`;
    badge.className = "badge badge-ok";
    const userInp = document.getElementById("itu-user");
    if (!userInp.value) userInp.value = data.username;
    const ogrInp = document.getElementById("itu-ogrno");
    if (!ogrInp.value) ogrInp.value = data.student_no || "";
  } else {
    badge.textContent = "Kayıtlı Değil";
    badge.className = "badge badge-muted";
  }

  const ntfyInp = document.getElementById("ntfy-topic-input");
  if (document.activeElement !== ntfyInp) {
    ntfyInp.value = data.ntfy_topic || "";
  }
  updatePushStatusLabel(data.subscribers_count);
  renderNotificationHistory(data.notifications || []);
}

function updatePushStatusLabel(serverCount) {
  const txtEl = document.getElementById("push-status-text");
  if (!("Notification" in window) || !("serviceWorker" in navigator) || !("PushManager" in window)) {
    txtEl.textContent = "Bu tarayıcı sekmesinde Web Push kapalı. iPhone'da Ana Ekrana Ekle'yi kullanarak açtığında aktif olur.";
    return;
  }
  const perm = Notification.permission;
  if (perm === "granted") {
    txtEl.textContent = `Bildirim izni aktif • Kayıtlı cihaz: ${serverCount}`;
  } else if (perm === "denied") {
    txtEl.textContent = "Bildirim izni kapalı. iPhone Ayarlar > İTÜ Cep > Bildirimler kısmından açabilirsin.";
  } else {
    txtEl.textContent = `Bildirimler henüz bu cihazda açılmadı (Kayıtlı cihaz: ${serverCount}).`;
  }
}

async function subscribeToPush() {
  if (!("Notification" in window) || !("PushManager" in window)) {
    showToast("Önce Safari'den 'Ana Ekrana Ekle' yapıp uygulamayı ana ekrandan açmalısın.");
    return;
  }
  try {
    const permission = await Notification.requestPermission();
    if (permission !== "granted") {
      showToast("Bildirim izni verilmedi.");
      return;
    }
    const reg = state.swRegistration || (await navigator.serviceWorker.ready);
    if (!state.vapidPublicKey) {
      const s = await apiFetch("/api/settings");
      state.vapidPublicKey = s.vapid_public_key;
    }
    let sub = await reg.pushManager.getSubscription();
    if (!sub) {
      sub = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(state.vapidPublicKey),
      });
    }
    const res = await apiFetch("/api/push/subscribe", {
      method: "POST",
      body: JSON.stringify({
        subscription: sub.toJSON(),
        device: navigator.platform || "iPhone",
      }),
    });
    updatePushStatusLabel(res.subscribers_count);
    showToast("Bu iPhone bildirimlere başarıyla bağlandı!");
  } catch (err) {
    showToast(`Bildirim kaydı hatası: ${err.message}`);
  }
}

function renderNotificationHistory(items) {
  const hash = JSON.stringify(items);
  if (state.renderedHashes.notifs === hash) return;
  state.renderedHashes.notifs = hash;

  const box = document.getElementById("notif-history-list");
  if (!items.length) {
    box.innerHTML = `<p class="muted-text">Henüz bildirim kaydı yok.</p>`;
    return;
  }
  box.innerHTML = items
    .map(
      (n) => `
      <div class="notif-item">
        <div class="notif-item-title">${escapeHtml(n.title)}</div>
        <div class="notif-item-body">${escapeHtml(n.body)}</div>
        <div class="notif-item-time">${formatTimeAgo(n.created_at)}</div>
      </div>
    `
    )
    .join("");
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function escapeAttr(str) {
  return escapeHtml(str).replace(/'/g, "&#39;");
}

/* ---------------- Bootstrap & Event Delegation ---------------- */

async function bootstrap() {
  initHourSelects();
  setMealSegment(state.selectedMeal, false);

  const dateInput = document.getElementById("menu-date-input");
  dateInput.value = todayIsoLocal();

  // Delegated listeners
  document.getElementById("menu-container").addEventListener("click", (e) => {
    const card = e.target.closest(".meal-card");
    if (card && card.dataset.foodId) {
      openFoodModal(card.dataset.foodId, card.dataset.foodName);
    }
  });

  document.getElementById("past-semester-chips").addEventListener("click", (e) => {
    const chip = e.target.closest(".sem-chip");
    if (chip && chip.dataset.semId) {
      state.selectedPastSemId = Number(chip.dataset.semId);
      renderPastSemestersBar();
    }
  });

  document.getElementById("past-grades-list").addEventListener("click", (e) => {
    const card = e.target.closest(".past-course-card");
    if (card && card.dataset.pastKey) {
      const k = card.dataset.pastKey;
      state.expandedPastCourses[k] = !state.expandedPastCourses[k];
      if (state.pastSemesters[state.selectedPastSemId]) {
        renderPastSemesterCourses(state.pastSemesters[state.selectedPastSemId]);
      }
    }
  });

  document.getElementById("refresh-balance-btn").addEventListener("click", () => refreshProfileBalance(true));

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker
      .register("/sw.js", { scope: "/" })
      .then((reg) => {
        state.swRegistration = reg;
      })
      .catch((e) => console.warn("SW register error:", e));
  }

  document.querySelectorAll(".tab-item").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.querySelectorAll("#tab-yemekhane .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => setMealSegment(btn.dataset.meal));
  });

  document.querySelectorAll("#grades-era-control .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => setGradeEra(btn.dataset.era));
  });

  document.querySelectorAll("#grade-source-pills .source-pill").forEach((btn) => {
    btn.addEventListener("click", () => setGradeSource(btn.dataset.source));
  });

  dateInput.addEventListener("change", () => loadMenu(false));
  document.getElementById("prev-day-btn").addEventListener("click", () => {
    dateInput.value = shiftIsoDate(dateInput.value || todayIsoLocal(), -1);
    loadMenu(false);
  });
  document.getElementById("next-day-btn").addEventListener("click", () => {
    dateInput.value = shiftIsoDate(dateInput.value || todayIsoLocal(), 1);
    loadMenu(false);
  });

  document.getElementById("header-refresh-btn").addEventListener("click", async () => {
    const btn = document.getElementById("header-refresh-btn");
    btn.classList.add("spinning");
    try {
      if (state.activeTab === "yemekhane") {
        await Promise.all([loadMenu(true), refreshProfileBalance(false)]);
      } else {
        await syncAllTabsInBackground();
      }
    } finally {
      setTimeout(() => btn.classList.remove("spinning"), 300);
    }
  });

  document.getElementById("close-modal-btn").addEventListener("click", () => {
    document.getElementById("food-modal").classList.add("hidden");
  });
  document.getElementById("food-modal").addEventListener("click", (e) => {
    if (e.target.id === "food-modal") e.currentTarget.classList.add("hidden");
  });

  document.getElementById("check-grades-now-btn").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Taranıyor...";
    try {
      const data = await apiFetch("/api/grades/check", { method: "POST" });
      state.grades = {
        snapshot: data.snapshot,
        semesters: data.semesters || (state.grades && state.grades.semesters) || [],
        has_credentials: true,
      };
      saveLocalCache();
      state.renderedHashes.grades = "";
      renderGrades();
      if (data.result.ok === false) {
        showToast(data.result.error || (data.result.errors || []).join(", "));
      } else if ((data.result.changes || []).length > 0) {
        showToast(`${data.result.changes.length} yeni/güncel not bulundu!`);
      } else {
        showToast("Notlar güncel, yeni girilen not yok.");
      }
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Kontrol Et";
    }
  });

  document.querySelectorAll(".day-pill").forEach((btn) => {
    btn.addEventListener("click", () => btn.classList.toggle("active"));
  });

  document.getElementById("save-hali-cfg-btn").addEventListener("click", async () => {
    const days = Array.from(document.querySelectorAll(".day-pill.active")).map((b) => Number(b.dataset.day));
    const enabled = document.getElementById("hali-enabled-toggle").checked;
    const start_hour = Number(document.getElementById("hali-start-hour").value);
    const end_hour = Number(document.getElementById("hali-end-hour").value);
    try {
      const res = await apiFetch("/api/halisaha/config", {
        method: "POST",
        body: JSON.stringify({ enabled, days, start_hour, end_hour }),
      });
      if (state.halisaha) state.halisaha.config = res.config;
      saveLocalCache();
      showToast("Halı saha alarm filtresi kaydedildi.");
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById("check-hali-now-btn").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Taranıyor...";
    try {
      const res = await apiFetch("/api/halisaha/check", { method: "POST" });
      if (state.halisaha) state.halisaha.status = res.status;
      saveLocalCache();
      renderHalisahaStatus(res.status);
      if (res.status.ok === false) {
        showToast(res.status.error || "KampüsKart taraması başarısız.");
      } else {
        const cnt = (res.status.matching_open || []).length;
        showToast(cnt > 0 ? `${cnt} uygun boş saat bulundu!` : "Tarama tamamlandı, şu an uygun boş saat yok.");
      }
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Şimdi Tara";
    }
  });

  document.getElementById("enable-push-btn").addEventListener("click", subscribeToPush);
  document.getElementById("test-push-btn").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/push/test", { method: "POST" });
      const d = res.delivery;
      if (d.sent_webpush > 0 || d.ntfy_sent) {
        showToast("Test bildirimi gönderildi!");
      } else {
        showToast("Önce 'Bildirimleri Aç' butonuna dokun.");
      }
      loadSettings();
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById("creds-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("save-creds-btn");
    btn.disabled = true;
    btn.textContent = "Doğrulanıyor...";
    try {
      const username = document.getElementById("itu-user").value.trim();
      const password = document.getElementById("itu-pass").value;
      const student_no = document.getElementById("itu-ogrno").value.trim();
      const res = await apiFetch("/api/settings/credentials", {
        method: "POST",
        body: JSON.stringify({ username, password, student_no }),
      });
      document.getElementById("itu-pass").value = "";
      showToast(res.message);
      await syncAllTabsInBackground();
    } catch (err) {
      showToast(err.message, 4500);
    } finally {
      btn.disabled = false;
      btn.textContent = "Doğrula ve Kaydet";
    }
  });

  document.getElementById("save-ntfy-btn").addEventListener("click", async () => {
    try {
      const ntfy_topic = document.getElementById("ntfy-topic-input").value.trim();
      await apiFetch("/api/settings/extra", {
        method: "POST",
        body: JSON.stringify({ ntfy_topic }),
      });
      showToast(ntfy_topic ? "Yedek ntfy kanalı kaydedildi." : "Yedek ntfy kanalı temizlendi.");
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById("unlock-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const pin = document.getElementById("pin-input").value;
    const errEl = document.getElementById("pin-error");
    errEl.classList.add("hidden");
    try {
      const res = await fetch("/api/auth/unlock", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pin }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Hatalı PIN");
      if (data.token) localStorage.setItem("itu_cep_token", data.token);
      document.getElementById("lock-screen").classList.add("hidden");
      await syncAllTabsInBackground();
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  // 1. Instant 0ms render from localStorage
  if (hydrateLocalCache()) {
    renderProfileCard();
    renderMenu();
    renderGrades();
    renderHalisaha();
    renderSettings();
  }

  const hashTab = (location.hash || "").replace("#", "");
  if (TAB_TITLES[hashTab]) {
    switchTab(hashTab);
  }

  // 2. Auth check & background sync
  const savedTok = localStorage.getItem("itu_cep_token");
  if (!savedTok) {
    const auth = await fetch("/api/auth/status").then((r) => r.json()).catch(() => ({ unlocked: true }));
    if (auth.pin_required && !auth.unlocked) {
      document.getElementById("lock-screen").classList.remove("hidden");
      return;
    }
  }

  await syncAllTabsInBackground();
}

document.addEventListener("DOMContentLoaded", bootstrap);
