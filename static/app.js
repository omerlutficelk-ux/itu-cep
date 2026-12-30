const LOCAL_CACHE_KEY = "itu_cep_state_v10";

const TR_MONTH_NAMES = [
  "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
  "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık",
];

const TR_SHORT_MONTHS = [
  "OCA", "ŞUB", "MAR", "NİS", "MAY", "HAZ",
  "TEM", "AĞU", "EYL", "EKİ", "KAS", "ARA",
];

const state = {
  activeTab: "yemekhane",
  previousNonSettingsTab: "yemekhane",
  selectedMeal: new Date().getHours() >= 15 ? "aksam" : "ogle",
  gradeEra: "current", // "current" | "past"
  mailFilter: "course", // "course" | "all"
  calFilter: "upcoming", // "upcoming" | "all"
  calYear: new Date().getFullYear(),
  calMonth: new Date().getMonth(),
  calSelectedDate: "",
  selectedPastSemId: null,
  expandedPastCourses: {},
  profile: null,
  menuByDate: {},
  foodDetails: {},
  grades: null,
  pastSemesters: {},
  mail: null,
  mailBodies: {},
  calendar: null,
  halisaha: null,
  settings: null,
  vapidPublicKey: "",
  swRegistration: null,
  renderedHashes: {},
};

const TAB_TITLES = {
  yemekhane: "Yemekhane",
  grades: "Notlarım",
  mail: "Duyuru & Mail",
  halisaha: "Ayazağa Halı Saha",
  calendar: "Takvim",
  settings: "Ayarlar & Bildirim",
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
        mail: state.mail,
        mailBodies: state.mailBodies,
        calendar: state.calendar,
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
    if (parsed.mail) state.mail = parsed.mail;
    if (parsed.mailBodies) state.mailBodies = parsed.mailBodies;
    if (parsed.calendar) state.calendar = parsed.calendar;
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
  if (diffSec < 60) return "Az önce kontrol edildi";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} dk önce kontrol edildi`;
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

/* ---------------- 0ms Tab Navigation ---------------- */

function switchTab(tabName) {
  if (!TAB_TITLES[tabName] || state.activeTab === tabName) return;
  if (tabName !== "settings") {
    state.previousNonSettingsTab = tabName;
  }
  state.activeTab = tabName;
  document.getElementById("page-title").textContent = TAB_TITLES[tabName];

  document.querySelectorAll(".tab-view.active").forEach((el) => el.classList.remove("active"));
  document.getElementById(`tab-${tabName}`).classList.add("active");

  document.querySelectorAll(".tab-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });

  const gearBtn = document.getElementById("header-settings-btn");
  if (gearBtn) {
    gearBtn.classList.toggle("active-gear", tabName === "settings");
  }

  if (tabName === "grades" && state.grades && state.grades.snapshot) {
    document.getElementById("grades-last-checked").textContent = formatTimeAgo(state.grades.snapshot.last_checked);
  } else if (tabName === "mail" && state.mail && state.mail.inbox) {
    document.getElementById("mail-last-checked").textContent = formatTimeAgo(state.mail.inbox.last_checked);
  } else if (tabName === "halisaha" && state.halisaha && state.halisaha.status) {
    document.getElementById("hali-last-checked").textContent = formatHalisahaSubtext(state.halisaha.status);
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
      renderBalance();
    }
    if (boot.yemekhane) {
      state.menuByDate[targetDate] = boot.yemekhane;
      renderMenu();
    }
    if (boot.grades) {
      state.grades = boot.grades;
      renderGrades();
    }
    if (boot.mail) {
      state.mail = boot.mail;
      renderMail();
    }
    if (boot.calendar) {
      state.calendar = boot.calendar;
      renderCalendar();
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

/* ---------------- Yemekhane & Bakiye ---------------- */

function renderBalance() {
  const p = state.profile || {};
  const valEl = document.getElementById("card-balance-val");
  const maskEl = document.getElementById("card-mask-txt");
  if (!valEl) return;
  valEl.textContent = p.balance || "— ₺";
  if (maskEl) maskEl.textContent = p.card_no ? `(${p.card_no})` : "";
}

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
      container.innerHTML = `<div class="empty-box">⚠️ ${escapeHtml(err.message)}</div>`;
    }
  }
}

function setMealSegment(meal, shouldRender = true) {
  state.selectedMeal = meal;
  document.querySelectorAll("#meal-segment-control .seg-btn").forEach((b) => {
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
    container.innerHTML = `<div class="empty-box">🍽️ Seçilen tarih ve öğün için yayınlanmış yemek menüsü bulunamadı.</div>`;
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
          ${item.has_allergen ? `<span class="allergen-tag">⚠️ Alerjen</span>` : ""}
          ${item.food_id ? `<span class="chip-btn">Besin ⓘ</span>` : ""}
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
    html += `<div class="callout-card warning"><h3>⚠️ Alerjen Bilgisi</h3><p>${details.allergens.map(escapeHtml).join(", ")}</p></div>`;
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

/* ---------------- Notlarım (Sadece ÖBS + İTÜ T-Skor Tahmini + Önceki Dönemler) ---------------- */

const ITU_GRADE_ORDER = ["DD", "DD+", "DC", "DC+", "CC", "CC+", "CB", "CB+", "BB", "BB+", "BA", "BA+", "AA"];

// İTÜ Senato Bağıl Değerlendirme Tablo 1 (ÜS-28.12.2023-852) T-skoru alt sınırları
const ITU_T_TABLE_1 = [
  { minAvg: 80.0, label: "Üstün Başarı", cuts: [27, 29, 32, 34, 37, 39, 42, 44, 47, 49, 52, 54, 57] },
  { minAvg: 70.0, label: "Mükemmel",     cuts: [29, 31, 34, 36, 39, 41, 44, 46, 49, 51, 54, 56, 59] },
  { minAvg: 62.5, label: "Pekiyi",       cuts: [31, 33, 36, 38, 41, 43, 46, 48, 51, 53, 56, 58, 61] },
  { minAvg: 57.5, label: "İyi",          cuts: [33, 35, 38, 40, 43, 45, 48, 50, 53, 55, 58, 60, 63] },
  { minAvg: 52.5, label: "Ortanın Üstü", cuts: [35, 37, 40, 42, 45, 47, 50, 52, 55, 57, 60, 62, 65] },
  { minAvg: 47.5, label: "Orta",         cuts: [37, 39, 42, 44, 47, 49, 52, 54, 57, 59, 62, 64, 67] },
  { minAvg: 42.5, label: "Zayıf",        cuts: [39, 41, 44, 46, 49, 51, 54, 56, 59, 61, 64, 66, 69] },
  { minAvg: -Infinity, label: "Kötü",    cuts: [41, 43, 46, 48, 51, 53, 56, 58, 61, 63, 66, 68, 71] },
];

function parseTrFloat(val) {
  if (val === null || val === undefined || val === "") return NaN;
  return parseFloat(String(val).trim().replace(",", "."));
}

function estimateCatalogLetter(score) {
  if (score >= 90) return "AA";
  if (score >= 85) return "BA+";
  if (score >= 80) return "BA";
  if (score >= 75) return "BB+";
  if (score >= 70) return "BB";
  if (score >= 65) return "CB+";
  if (score >= 60) return "CB";
  if (score >= 55) return "CC+";
  if (score >= 50) return "CC";
  if (score >= 45) return "DC+";
  if (score >= 40) return "DC";
  if (score >= 35) return "DD+";
  if (score >= 30) return "DD";
  return "FF";
}

function estimatePillTone(letter) {
  if (["AA", "BA+", "BA", "BB+", "BB"].includes(letter)) return "high";
  if (["CB+", "CB", "CC+", "CC"].includes(letter)) return "";
  if (["DC+", "DC", "DD+", "DD"].includes(letter)) return "low";
  return "fail";
}

function estimateCourseLetterGrade(obsItems) {
  const graded = (obsItems || []).filter((it) => it.has_grade && Number.isFinite(parseTrFloat(it.grade)));
  if (!graded.length) return null;

  // Exclude 0% raw quizzes when positive-weight items exist (prevents double-counting Top-N quiz items)
  const posWeighted = graded.filter((it) => {
    const w = parseTrFloat(it.weight);
    return Number.isFinite(w) && w > 0;
  });

  const active = posWeighted.length > 0 ? posWeighted : graded;
  const hasExplicitWeights = posWeighted.length > 0;

  const rawWeights = active.map((it) => (hasExplicitWeights ? parseTrFloat(it.weight) : 1));
  const totalWeight = rawWeights.reduce((a, b) => a + b, 0);
  if (totalWeight <= 0) return null;

  const normW = rawWeights.map((w) => w / totalWeight);
  const myMean = active.reduce((acc, it, idx) => acc + normW[idx] * parseTrFloat(it.grade), 0);

  const allHaveStats = active.every(
    (it) => Number.isFinite(parseTrFloat(it.average)) && Number.isFinite(parseTrFloat(it.std_dev)) && parseTrFloat(it.std_dev) > 0
  );
  const maxN = Math.max(0, ...active.map((it) => Number(it.student_count) || 0));
  const weightInfo = hasExplicitWeights ? ` • %${Math.round(totalWeight)} açıklandı` : "";

  // Small classes (<10) or missing class std_dev -> fallback to Mutlak/Katalog
  if (!allHaveStats || (maxN > 0 && maxN < 10)) {
    const letter = estimateCatalogLetter(myMean);
    return {
      letter,
      tone: estimatePillTone(letter),
      meta: `Ortalaman: ${myMean.toFixed(1)} • Katalog tahmini${weightInfo}`,
    };
  }

  const classMean = active.reduce((acc, it, idx) => acc + normW[idx] * parseTrFloat(it.average), 0);
  const stds = active.map((it) => parseTrFloat(it.std_dev));

  // Combine standard deviations across correlated exams (rho = 0.75)
  let varSum = 0;
  for (let i = 0; i < active.length; i++) {
    for (let j = 0; j < active.length; j++) {
      const rho = i === j ? 1.0 : 0.75;
      varSum += rho * (normW[i] * stds[i]) * (normW[j] * stds[j]);
    }
  }
  const classStd = Math.sqrt(Math.max(varSum, 0.01));
  const tScore = 50 + 10 * ((myMean - classMean) / classStd);

  const band = ITU_T_TABLE_1.find((r) => classMean >= r.minAvg) || ITU_T_TABLE_1[ITU_T_TABLE_1.length - 1];
  let letter = "FF";
  for (let k = 0; k < ITU_GRADE_ORDER.length; k++) {
    if (tScore >= band.cuts[k]) {
      letter = ITU_GRADE_ORDER[k];
    } else {
      break;
    }
  }

  return {
    letter,
    tone: estimatePillTone(letter),
    meta: `Ort: ${myMean.toFixed(1)} (Sınıf: ${classMean.toFixed(1)}) • T-Skor: ${tScore.toFixed(1)}${weightInfo}`,
  };
}

function setGradeEra(era) {
  state.gradeEra = era;
  document.querySelectorAll("#grades-era-control .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.era === era);
  });
  document.getElementById("grades-current-pane").classList.toggle("hidden", era !== "current");
  document.getElementById("grades-past-pane").classList.toggle("hidden", era !== "past");

  if (era === "past") {
    renderPastSemestersSelect();
  }
}

function renderGrades() {
  if (!state.grades) return;
  document.getElementById("grades-no-creds").classList.toggle("hidden", Boolean(state.grades.has_credentials));
  const snap = state.grades.snapshot || {};
  document.getElementById("grades-semester-label").textContent = snap.semester_name || "Aktif Dönem (ÖBS)";
  document.getElementById("grades-last-checked").textContent = formatTimeAgo(snap.last_checked);

  const courses = snap.courses || [];
  const hash = JSON.stringify(courses);
  if (state.renderedHashes.grades === hash) return;
  state.renderedHashes.grades = hash;

  const listEl = document.getElementById("grades-list");
  if (courses.length === 0) {
    listEl.innerHTML = `<div class="empty-box">📚 Henüz ders/not verisi çekilmedi. <strong>"Şimdi Kontrol Et"</strong> butonuna dokun.</div>`;
    return;
  }

  // Only render official ÖBS courses & items (Ninova removed as requested)
  const obsCourses = courses.filter((c) => c.sinif_id || (c.obs_items && c.obs_items.length) || c.letter_grade);

  listEl.innerHTML = obsCourses
    .map((c) => {
      const obsRows = (c.obs_items || []).map((it) => {
        const metaParts = [];
        if (it.weight) metaParts.push(`Katkı: %${it.weight}`);
        if (it.average) metaParts.push(`Ort: ${it.average}`);
        if (it.rank && it.student_count) metaParts.push(`Sıra: ${it.rank}/${it.student_count}`);
        return `
          <div class="grade-row">
            <div>
              <div class="grade-item-title">${escapeHtml(it.name)}</div>
              ${metaParts.length ? `<div class="grade-item-meta">${escapeHtml(metaParts.join(" • "))}</div>` : ""}
            </div>
            <div class="grade-score ${it.has_grade ? "" : "pending"}">${it.has_grade ? escapeHtml(it.grade) : "Girilmedi"}</div>
          </div>
        `;
      });

      const est = !c.letter_grade ? estimateCourseLetterGrade(c.obs_items) : null;
      const estHtml = est
        ? `
          <div class="estimate-footer">
            <div>
              <div class="estimate-label">Şu anki tahmini harf notu:</div>
              <div class="estimate-meta">${escapeHtml(est.meta)}</div>
            </div>
            <span class="estimate-pill ${est.tone}">~ ${escapeHtml(est.letter)}</span>
          </div>
        `
        : "";

      return `
        <div class="course-card">
          <div class="course-header">
            <div>
              <div class="course-code">${escapeHtml(c.code)} ${c.crn ? `<span class="muted-text">(CRN ${escapeHtml(c.crn)})</span>` : ""}</div>
              <div class="course-title">${escapeHtml(c.title)}</div>
            </div>
            ${c.letter_grade ? `<span class="letter-pill">${escapeHtml(c.letter_grade)}</span>` : ""}
          </div>
          <div class="grade-table">
            ${obsRows.length ? obsRows.join("") : `<div class="muted-text">Henüz ÖBS'de sınav veya ödev kalemi açılmamış.</div>`}
          </div>
          ${estHtml}
        </div>
      `;
    })
    .join("");

  if (state.gradeEra === "past") {
    renderPastSemestersSelect();
  }
}

/* ---------------- Önceki Dönemler ---------------- */

function renderPastSemestersSelect() {
  const sel = document.getElementById("past-semester-select");
  const summaryEl = document.getElementById("past-semester-summary");
  const allSems = (state.grades && state.grades.semesters) || [];
  const pastSems = allSems.filter((s) => !s.is_current);

  if (!pastSems.length) {
    sel.innerHTML = `<option value="">Önceki dönem bulunamadı</option>`;
    summaryEl.classList.add("hidden");
    document.getElementById("past-grades-list").innerHTML = `<div class="empty-box">Önceki dönemleri çekmek için Aktif Dönem'deki <strong>"Şimdi Kontrol Et"</strong> butonuna bir kez bas.</div>`;
    return;
  }

  if (!state.selectedPastSemId || !pastSems.some((s) => s.id === state.selectedPastSemId)) {
    state.selectedPastSemId = pastSems[0].id;
  }

  sel.innerHTML = pastSems
    .map((s) => `<option value="${s.id}" ${s.id === state.selectedPastSemId ? "selected" : ""}>${escapeHtml(s.name)}</option>`)
    .join("");

  const activeMeta = pastSems.find((s) => s.id === state.selectedPastSemId);
  if (activeMeta && (activeMeta.yano || activeMeta.gano || activeMeta.credit)) {
    summaryEl.classList.remove("hidden");
    summaryEl.innerHTML = `
      <span>Dönem Ort: <strong>${escapeHtml(activeMeta.yano || "—")}</strong></span>
      <span>GANO: <strong>${escapeHtml(activeMeta.gano || "—")}</strong></span>
      <span>Kredi: <strong>${escapeHtml(activeMeta.credit || "—")}</strong></span>
    `;
  } else {
    summaryEl.classList.add("hidden");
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
                if (it.weight) meta.push(`Katkı: %${it.weight}`);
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
              <div class="course-code">${escapeHtml(c.code)} ${c.crn ? `<span class="muted-text">(CRN ${escapeHtml(c.crn)})</span>` : ""}</div>
              <div class="course-title">${escapeHtml(c.title)}</div>
              ${hasDetails ? `<div class="expand-hint">${expanded ? "Sınav notlarını gizle ▴" : "Sınav notlarını göster ▾"}</div>` : ""}
            </div>
            <span class="letter-pill">${escapeHtml(c.letter_grade || "—")}</span>
          </div>
          ${rowsHtml}
        </div>
      `;
    })
    .join("");
}

/* ---------------- Duyuru & İTÜ Mail ---------------- */

function formatShortDate(isoStr) {
  if (!isoStr) return "";
  const dt = new Date(isoStr);
  if (isNaN(dt.getTime())) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - dt.getTime()) / 1000));
  if (diffSec < 3600) return `${Math.max(1, Math.floor(diffSec / 60))} dk`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} sa`;
  return dt.toLocaleDateString("tr-TR", { day: "2-digit", month: "short" });
}

function setMailFilter(filter) {
  state.mailFilter = filter;
  document.querySelectorAll("#mail-filter-control .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.filter === filter);
  });
  state.renderedHashes.mail = "";
  renderMail();
}

function mailBadgeClass(src) {
  if (src === "Ninova") return "ninova";
  if (src === "Moodle") return "moodle";
  if (src === "İTÜ Mail") return "";
  return "other";
}

function renderMail() {
  if (!state.mail) return;
  document.getElementById("mail-no-creds").classList.toggle("hidden", Boolean(state.mail.has_credentials));
  const inbox = state.mail.inbox || {};
  document.getElementById("mail-last-checked").textContent = formatTimeAgo(inbox.last_checked);

  const allItems = inbox.items || [];
  const filtered = state.mailFilter === "course" ? allItems.filter((it) => it.is_course) : allItems;

  const hash = JSON.stringify({ f: state.mailFilter, items: filtered });
  if (state.renderedHashes.mail === hash) return;
  state.renderedHashes.mail = hash;

  const listEl = document.getElementById("mail-list");
  if (allItems.length === 0) {
    listEl.innerHTML = `<div class="empty-box">📩 Henüz mail/duyuru çekilmedi. <strong>"Şimdi Kontrol Et"</strong> butonuna dokun.</div>`;
    return;
  }

  if (filtered.length === 0) {
    listEl.innerHTML = `<div class="empty-box">Şu an son mailler arasında ders/hoca duyurusu görünmüyor. Diğer iletileri görmek için <strong>"Tüm Mailler"</strong> sekmesine geçebilirsin.</div>`;
    return;
  }

  listEl.innerHTML = filtered
    .map(
      (it) => `
      <div class="mail-card" data-uid="${it.uid}">
        <div class="mail-top-row">
          <div class="mail-tags">
            <span class="mail-badge ${mailBadgeClass(it.source)}">${escapeHtml(it.source)}</span>
            ${it.course ? `<span class="mail-course-tag">${escapeHtml(it.course)}</span>` : ""}
          </div>
          <span class="mail-date">${escapeHtml(formatShortDate(it.date_iso))}</span>
        </div>
        <div class="mail-sender">
          ${!it.seen ? `<span class="unread-dot"></span>` : ""}
          <span>${escapeHtml(it.sender)}</span>
        </div>
        <div class="mail-title">${escapeHtml(it.display_title)}</div>
      </div>
    `
    )
    .join("");
}

function linkifyEscapedText(rawText) {
  const escaped = escapeHtml(rawText);
  return escaped.replace(
    /(https?:\/\/[^\s<>"']+)/g,
    (url) => `<a href="${url}" target="_blank" rel="noopener noreferrer">${url}</a>`
  );
}

async function openMailModal(uid) {
  const modal = document.getElementById("food-modal");
  const titleEl = document.getElementById("modal-food-title");
  const bodyEl = document.getElementById("modal-food-body");

  const items = ((state.mail && state.mail.inbox && state.mail.inbox.items) || []);
  const summary = items.find((x) => Number(x.uid) === Number(uid));
  titleEl.textContent = (summary && (summary.course || summary.source)) || "Duyuru & Mail";
  modal.classList.remove("hidden");

  if (state.mailBodies[uid]) {
    renderMailDetailBody(bodyEl, state.mailBodies[uid], summary);
    return;
  }

  bodyEl.innerHTML = `<p class="muted-text">İçerik yükleniyor...</p>`;
  try {
    const res = await apiFetch(`/api/mail/message/${uid}`);
    if (res.ok && res.detail) {
      state.mailBodies[uid] = res.detail;
      saveLocalCache();
      renderMailDetailBody(bodyEl, res.detail, summary);
    }
  } catch (err) {
    bodyEl.innerHTML = `<p class="muted-text">Mesaj açılamadı: ${escapeHtml(err.message)}</p>`;
  }
}

function renderMailDetailBody(bodyEl, det, summary) {
  const dtStr = det.date_iso
    ? new Date(det.date_iso).toLocaleString("tr-TR", {
        day: "2-digit",
        month: "long",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      })
    : "";

  const attachHtml =
    det.attachments && det.attachments.length
      ? `<div class="mail-attachments">${det.attachments
          .map((f) => `<span class="chip-btn">📎 ${escapeHtml(f)}</span>`)
          .join("")}</div>`
      : "";

  bodyEl.innerHTML = `
    <div class="mail-reader-meta">
      <div><strong style="color:#f8fafc;">${escapeHtml(det.subject || (summary && summary.display_title) || "")}</strong></div>
      <div style="margin-top:4px;">Gönderen: ${escapeHtml((summary && summary.sender) || det.from || "")}</div>
      ${dtStr ? `<div>Tarih: ${escapeHtml(dtStr)}</div>` : ""}
    </div>
    <div class="mail-reader-body">${linkifyEscapedText(det.body || "")}</div>
    ${attachHtml}
  `;
}

/* ---------------- Takvim (Finaller + Ninova Ödevler + Kişisel Etkinlikler) ---------------- */

function getCountdownInfo(dateStr) {
  const todayStr = todayIsoLocal();
  const [y1, m1, d1] = todayStr.split("-").map(Number);
  const [y2, m2, d2] = String(dateStr || "").split("-").map(Number);
  if (!y2 || !m2 || !d2) return { text: "", urgent: false, diffDays: 999 };
  const t0 = new Date(y1, m1 - 1, d1).getTime();
  const t1 = new Date(y2, m2 - 1, d2).getTime();
  const diffDays = Math.round((t1 - t0) / 86400000);
  if (diffDays < 0) return { text: "Geçti", urgent: false, diffDays };
  if (diffDays === 0) return { text: "Bugün!", urgent: true, diffDays };
  if (diffDays === 1) return { text: "Yarın!", urgent: true, diffDays };
  if (diffDays <= 3) return { text: `${diffDays} gün kaldı`, urgent: true, diffDays };
  return { text: `${diffDays} gün`, urgent: false, diffDays };
}

function kindLabel(kind) {
  if (kind === "final") return "🎓 Final";
  if (kind === "homework") return "📝 Ödev";
  if (kind === "midterm") return "✍️ Vize / Quiz";
  return "⭐ Etkinlik";
}

function renderCalendar() {
  if (!state.calendar) return;
  document.getElementById("cal-no-creds").classList.toggle("hidden", Boolean(state.calendar.has_credentials));

  const events = state.calendar.events || [];
  renderMiniMonthGrid(events);
  renderCalendarEventsList(events);
}

function renderMiniMonthGrid(events) {
  const year = state.calYear;
  const month = state.calMonth;
  document.getElementById("cal-month-title").textContent = `${TR_MONTH_NAMES[month]} ${year}`;

  const firstDay = new Date(year, month, 1);
  // Convert JS Sunday=0..Saturday=6 to Monday=0..Sunday=6
  const startOffset = (firstDay.getDay() + 6) % 7;
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const todayStr = todayIsoLocal();

  const eventsByDate = {};
  events.forEach((ev) => {
    const d = ev.date;
    if (!d) return;
    if (!eventsByDate[d]) eventsByDate[d] = new Set();
    if (ev.kind === "final") eventsByDate[d].add("final");
    else if (ev.kind === "homework") eventsByDate[d].add("hw");
    else eventsByDate[d].add("custom");
  });

  const cells = [];
  for (let i = 0; i < startOffset; i++) {
    cells.push(`<div class="cal-day-cell empty"></div>`);
  }

  for (let day = 1; day <= daysInMonth; day++) {
    const iso = `${year}-${String(month + 1).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
    const kinds = eventsByDate[iso];
    let dotsHtml = `<div class="cal-dots">`;
    if (kinds) {
      if (kinds.has("final")) dotsHtml += `<i class="dot dot-final"></i>`;
      if (kinds.has("hw")) dotsHtml += `<i class="dot dot-hw"></i>`;
      if (kinds.has("custom")) dotsHtml += `<i class="dot dot-custom"></i>`;
    }
    dotsHtml += `</div>`;

    const cls = [
      "cal-day-cell",
      iso === todayStr ? "today" : "",
      iso === state.calSelectedDate ? "selected" : "",
    ]
      .filter(Boolean)
      .join(" ");

    cells.push(`
      <button type="button" class="${cls}" data-cal-date="${iso}">
        <span>${day}</span>
        ${dotsHtml}
      </button>
    `);
  }

  document.getElementById("cal-days-grid").innerHTML = cells.join("");

  const dayBar = document.getElementById("cal-selected-day-bar");
  if (state.calSelectedDate) {
    const [yy, mm, dd] = state.calSelectedDate.split("-").map(Number);
    document.getElementById("cal-selected-day-label").textContent = `📅 ${dd} ${TR_MONTH_NAMES[mm - 1]} ${yy} etkinlikleri`;
    dayBar.classList.remove("hidden");
  } else {
    dayBar.classList.add("hidden");
  }
}

function renderCalendarEventsList(events) {
  const listEl = document.getElementById("cal-events-list");
  const todayStr = todayIsoLocal();

  let visible = events;
  if (state.calSelectedDate) {
    visible = events.filter((ev) => ev.date === state.calSelectedDate);
  } else if (state.calFilter === "upcoming") {
    visible = events.filter((ev) => (ev.date || "") >= todayStr);
  }

  if (!visible.length) {
    if (state.calSelectedDate) {
      listEl.innerHTML = `<div class="empty-box">Seçtiğin günde kayıtlı sınav, ödev veya etkinlik yok.</div>`;
    } else {
      listEl.innerHTML = `<div class="empty-box">📅 Yaklaşan sınav veya ödev bulunamadı. Sağ üstteki <strong>"+ Etkinlik Ekle"</strong> butonuyla kendi vize/etkinliklerini ekleyebilirsin.</div>`;
    }
    return;
  }

  listEl.innerHTML = visible
    .map((ev) => {
      const [yy, mm, dd] = String(ev.date || "2027-01-01").split("-").map(Number);
      const monShort = TR_SHORT_MONTHS[(mm || 1) - 1] || "";
      const cd = getCountdownInfo(ev.date);
      const metaParts = [];
      if (ev.time_label) metaParts.push(`🕒 ${ev.time_label}`);
      if (ev.location) metaParts.push(ev.location);

      return `
        <div class="cal-event-card">
          <div class="cal-date-box">
            <div class="cal-date-day">${String(dd).padStart(2, "0")}</div>
            <div class="cal-date-mon">${escapeHtml(monShort)}</div>
          </div>
          <div class="cal-event-main">
            <div class="cal-event-top">
              <div class="mail-tags">
                <span class="cal-type-tag ${escapeAttr(ev.kind)}">${escapeHtml(kindLabel(ev.kind))}</span>
                ${ev.course ? `<span class="mail-course-tag">${escapeHtml(ev.course)}</span>` : ""}
              </div>
              <span class="cal-countdown ${cd.urgent ? "urgent" : ""}">${escapeHtml(cd.text)}</span>
            </div>
            <div class="cal-event-title">${escapeHtml(ev.title)}</div>
            ${metaParts.length ? `<div class="cal-event-meta">${escapeHtml(metaParts.join(" • "))}</div>` : ""}
            ${ev.editable ? `<button type="button" class="cal-delete-btn" data-del-ev="${escapeAttr(ev.id)}">Sil ✕</button>` : ""}
          </div>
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

function formatHalisahaSubtext(st) {
  const base = formatTimeAgo(st && st.last_checked);
  const dr = st && st.date_range;
  if (!dr || !dr.min || !dr.max) return base;
  const [, m1, d1] = String(dr.min).split("-").map(Number);
  const [, m2, d2] = String(dr.max).split("-").map(Number);
  if (!m1 || !d1 || !m2 || !d2) return base;
  const mon1 = (TR_MONTH_NAMES[m1 - 1] || "").slice(0, 3);
  const mon2 = (TR_MONTH_NAMES[m2 - 1] || "").slice(0, 3);
  return `${base} • ${d1} ${mon1} – ${d2} ${mon2} açık`;
}

function renderBookedSessions(st) {
  const badgeEl = document.getElementById("hali-booked-badge");
  const listEl = document.getElementById("hali-booked-list");
  if (!badgeEl || !listEl) return;

  const sessions = (st && st.booked_sessions) || [];
  const activeCount = sessions.filter((b) => !b.is_past).length;

  badgeEl.textContent = activeCount > 0 ? `${activeCount} Aktif` : "Yok";
  badgeEl.className = activeCount > 0 ? "badge badge-ok" : "badge badge-muted";

  if (!sessions.length) {
    listEl.innerHTML = `<div class="booked-empty">Henüz alınmış aktif bir seansın görünmüyor.</div>`;
    return;
  }

  listEl.innerHTML = sessions
    .map((b) => {
      const cd = b.iso_date ? getCountdownInfo(b.iso_date) : { text: "" };
      const rightLabel = b.is_past ? "Geçti" : cd.text ? `${cd.text} • Alındı ✓` : "Alındı ✓";
      const dateLine = [b.day_name, b.date].filter(Boolean).join(" • ");
      return `
        <div class="booked-slot-card ${b.is_past ? "past" : ""}">
          <div>
            <div class="booked-slot-title">⚽ ${escapeHtml(b.time)} <span class="muted-text" style="font-weight:500;">(${escapeHtml(b.facility)})</span></div>
            <div class="booked-slot-sub">${escapeHtml(dateLine)}</div>
          </div>
          <span class="booked-pill">${escapeHtml(rightLabel)}</span>
        </div>
      `;
    })
    .join("");
}

function renderHalisahaStatus(st) {
  const sub = document.getElementById("hali-last-checked");
  const box = document.getElementById("hali-slots-container");
  sub.textContent = formatHalisahaSubtext(st);
  renderBookedSessions(st);

  const hash = JSON.stringify(st || {});
  if (state.renderedHashes.halisaha === hash) return;
  state.renderedHashes.halisaha = hash;

  if (!st || !st.last_checked) {
    box.innerHTML = `<div class="empty-box">⚽ Henüz tarama yapılmadı. Hemen görmek için <strong>"Şimdi Tara"</strong> butonuna basabilirsin.</div>`;
    return;
  }

  if (st.ok === false && st.error) {
    box.innerHTML = `<div class="callout-card warning"><h3>⚠️ Bağlantı Durumu</h3><p>${escapeHtml(st.error)}</p></div>`;
    return;
  }

  const matching = st.matching_open || [];
  if (matching.length === 0) {
    const totalOther = (st.all_open || []).length;
    box.innerHTML = `
      <div class="empty-box">
        Şu an seçtiğin gün/saat aralığında boş saha görünmüyor.<br/>
        <span class="muted-text">(Taranan toplam seans: ${st.total_slots_seen || 0}, filtre dışı boş: ${totalOther})</span><br/>
        Boş yer açıldığı an iPhone'una bildirim düşecek!
      </div>
    `;
    return;
  }

  box.innerHTML = matching
    .map(
      (s) => `
      <div class="slot-card">
        <div>
          <div class="slot-time">🟢 ${escapeHtml(s.time)} ${s.price ? `<span class="muted-text">(${escapeHtml(s.price)})</span>` : ""}</div>
          <div class="slot-date">${escapeHtml(s.day_name)} • ${escapeHtml(s.date)}</div>
        </div>
        <a href="${escapeAttr(s.url || st.portal_url)}" target="_blank" rel="noopener" class="btn-primary" style="text-decoration:none;">
          Hemen Al ↗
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
    txtEl.textContent = `✅ Bildirim izni açık (Kayıtlı cihaz sayısı: ${serverCount}).`;
  } else if (perm === "denied") {
    txtEl.textContent = "⚠️ Bildirim izni reddedilmiş. iPhone Ayarlar > İTÜ Cep > Bildirimler kısmından açabilirsin.";
  } else {
    txtEl.textContent = `Bildirimler henüz bu cihazda etkinleştirilmedi (Kayıtlı cihaz: ${serverCount}).`;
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
    showToast("🎉 Bu iPhone bildirimlere başarıyla bağlandı!");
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

/* ---------------- Bootstrap ---------------- */

async function bootstrap() {
  initHourSelects();
  setMealSegment(state.selectedMeal, false);

  const dateInput = document.getElementById("menu-date-input");
  dateInput.value = todayIsoLocal();

  document.getElementById("menu-container").addEventListener("click", (e) => {
    const card = e.target.closest(".meal-card");
    if (card && card.dataset.foodId) {
      openFoodModal(card.dataset.foodId, card.dataset.foodName);
    }
  });

  document.getElementById("past-semester-select").addEventListener("change", (e) => {
    const val = Number(e.target.value);
    if (val) {
      state.selectedPastSemId = val;
      renderPastSemestersSelect();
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

  document.getElementById("mail-list").addEventListener("click", (e) => {
    const card = e.target.closest(".mail-card");
    if (card && card.dataset.uid) {
      openMailModal(Number(card.dataset.uid));
    }
  });

  document.querySelectorAll("#mail-filter-control .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => setMailFilter(btn.dataset.filter));
  });

  document.getElementById("check-mail-now-btn").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Kontrol Ediliyor...";
    try {
      const res = await apiFetch("/api/mail/check", { method: "POST" });
      state.mail = { inbox: res.inbox, has_credentials: true };
      saveLocalCache();
      state.renderedHashes.mail = "";
      renderMail();
      if (res.result && res.result.ok === false) {
        showToast(res.result.error || "Mail kontrolü başarısız.");
      } else if (res.result && res.result.new_count > 0) {
        showToast(`📩 ${res.result.new_count} yeni ileti bulundu!`);
      } else {
        showToast("Posta kutun güncel.");
      }
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Şimdi Kontrol Et";
    }
  });

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker
      .register("/sw.js", { scope: "/" })
      .then((reg) => {
        state.swRegistration = reg;
        reg.update().catch(() => {});
      })
      .catch((e) => console.warn("SW register error:", e));
  }

  document.querySelectorAll(".tab-item").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  // Top-right Settings gear button toggles Settings <-> previous tab
  document.getElementById("header-settings-btn").addEventListener("click", () => {
    if (state.activeTab === "settings") {
      switchTab(state.previousNonSettingsTab || "yemekhane");
    } else {
      switchTab("settings");
    }
  });

  // Calendar listeners
  document.getElementById("cal-prev-month").addEventListener("click", () => {
    state.calMonth -= 1;
    if (state.calMonth < 0) {
      state.calMonth = 11;
      state.calYear -= 1;
    }
    renderCalendar();
  });

  document.getElementById("cal-next-month").addEventListener("click", () => {
    state.calMonth += 1;
    if (state.calMonth > 11) {
      state.calMonth = 0;
      state.calYear += 1;
    }
    renderCalendar();
  });

  document.getElementById("cal-days-grid").addEventListener("click", (e) => {
    const cell = e.target.closest("[data-cal-date]");
    if (!cell) return;
    const clickedDate = cell.dataset.calDate;
    state.calSelectedDate = state.calSelectedDate === clickedDate ? "" : clickedDate;
    renderCalendar();
  });

  document.getElementById("cal-clear-day-btn").addEventListener("click", () => {
    state.calSelectedDate = "";
    renderCalendar();
  });

  document.querySelectorAll("#cal-filter-chips .cal-f-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.calFilter = btn.dataset.cfilter;
      state.calSelectedDate = "";
      document.querySelectorAll("#cal-filter-chips .cal-f-chip").forEach((b) => {
        b.classList.toggle("active", b.dataset.cfilter === state.calFilter);
      });
      renderCalendar();
    });
  });

  document.getElementById("sync-cal-btn").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const res = await apiFetch("/api/calendar/sync", { method: "POST" });
      state.calendar = { ...res.calendar, has_credentials: true };
      saveLocalCache();
      renderCalendar();
      showToast("📅 Final ve ödev takvimi güncellendi!");
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("open-add-event-btn").addEventListener("click", () => {
    document.getElementById("ev-date").value = state.calSelectedDate || todayIsoLocal();
    document.getElementById("event-modal").classList.remove("hidden");
  });

  document.getElementById("close-event-modal-btn").addEventListener("click", () => {
    document.getElementById("event-modal").classList.add("hidden");
  });
  document.getElementById("event-modal").addEventListener("click", (e) => {
    if (e.target.id === "event-modal") e.currentTarget.classList.add("hidden");
  });

  document.getElementById("add-event-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("save-event-btn");
    btn.disabled = true;
    try {
      const payload = {
        title: document.getElementById("ev-title").value.trim(),
        kind: document.getElementById("ev-kind").value,
        course: document.getElementById("ev-course").value.trim(),
        date: document.getElementById("ev-date").value,
        time: document.getElementById("ev-time").value,
        location: document.getElementById("ev-location").value.trim(),
      };
      const res = await apiFetch("/api/calendar/events", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.calendar = { ...res.calendar, has_credentials: Boolean(state.settings && state.settings.has_credentials) };
      saveLocalCache();
      document.getElementById("add-event-form").reset();
      document.getElementById("event-modal").classList.add("hidden");
      renderCalendar();
      showToast("✅ Etkinlik takvimine eklendi!");
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("cal-events-list").addEventListener("click", async (e) => {
    const delBtn = e.target.closest("[data-del-ev]");
    if (!delBtn) return;
    const evId = delBtn.dataset.delEv;
    try {
      const res = await apiFetch(`/api/calendar/events/${encodeURIComponent(evId)}`, { method: "DELETE" });
      state.calendar = { ...res.calendar, has_credentials: Boolean(state.settings && state.settings.has_credentials) };
      saveLocalCache();
      renderCalendar();
      showToast("🗑️ Etkinlik silindi.");
    } catch (err) {
      showToast(err.message);
    }
  });

  document.querySelectorAll("#meal-segment-control .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => setMealSegment(btn.dataset.meal));
  });

  document.querySelectorAll("#grades-era-control .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => setGradeEra(btn.dataset.era));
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
      if (state.activeTab === "yemekhane") await loadMenu(true);
      else await syncAllTabsInBackground();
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
    btn.textContent = "Kontrol Ediliyor...";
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
        showToast(`🎉 ${data.result.changes.length} yeni/güncel not bulundu!`);
      } else {
        showToast("Şu an yeni girilen bir not yok.");
      }
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Şimdi Kontrol Et";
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
      showToast("✅ Halı saha alarm filtresi kaydedildi!");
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
        showToast(cnt > 0 ? `⚽ ${cnt} uygun boş saat bulundu!` : "Tarama tamamlandı, şu an uygun boş saat yok.");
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
        showToast("🔔 Test bildirimi gönderildi!");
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
    btn.textContent = "İTÜ Girişi Doğrulanıyor...";
    try {
      const username = document.getElementById("itu-user").value.trim();
      const password = document.getElementById("itu-pass").value;
      const student_no = document.getElementById("itu-ogrno").value.trim();
      const res = await apiFetch("/api/settings/credentials", {
        method: "POST",
        body: JSON.stringify({ username, password, student_no }),
      });
      document.getElementById("itu-pass").value = "";
      showToast(`🎉 ${res.message}`);
      await syncAllTabsInBackground();
    } catch (err) {
      showToast(`❌ ${err.message}`, 4500);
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
      showToast(ntfy_topic ? "✅ Yedek ntfy kanalı kaydedildi!" : "Yedek ntfy kanalı temizlendi.");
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

  document.getElementById("refresh-balance-btn").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const res = await apiFetch("/api/profile/refresh", { method: "POST" });
      if (res.profile) {
        state.profile = res.profile;
        saveLocalCache();
        renderBalance();
        showToast("💳 Kart bakiyesi güncellendi!");
      }
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
    }
  });

  // 1. Instant 0ms render from localStorage
  if (hydrateLocalCache()) {
    renderBalance();
    renderMenu();
    renderGrades();
    renderMail();
    renderCalendar();
    renderHalisaha();
    renderSettings();
  }

  const hashTab = (location.hash || "").replace("#", "");
  if (TAB_TITLES[hashTab]) {
    switchTab(hashTab);
  }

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
