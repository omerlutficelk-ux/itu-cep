const state = {
  activeTab: "yemekhane",
  selectedMeal: "ogle",
  menuData: null,
  vapidPublicKey: "",
  swRegistration: null,
};

const TAB_TITLES = {
  yemekhane: "Yemekhane",
  grades: "Notlarım",
  halisaha: "Ayazağa Halı Saha",
  settings: "Ayarlar & Bildirim",
};

function showToast(msg, duration = 3200) {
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

/* ---------------- Navigation ---------------- */

function switchTab(tabName) {
  if (!TAB_TITLES[tabName]) return;
  state.activeTab = tabName;
  document.getElementById("page-title").textContent = TAB_TITLES[tabName];

  document.querySelectorAll(".tab-view").forEach((el) => el.classList.remove("active"));
  document.getElementById(`tab-${tabName}`).classList.add("active");

  document.querySelectorAll(".tab-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });

  if (tabName === "yemekhane" && !state.menuData) loadMenu();
  if (tabName === "grades") loadGrades();
  if (tabName === "halisaha") loadHalisaha();
  if (tabName === "settings") loadSettings();
}

window.switchTab = switchTab;

/* ---------------- Yemekhane ---------------- */

async function loadMenu(forceRefresh = false) {
  const dateInput = document.getElementById("menu-date-input");
  if (!dateInput.value) {
    dateInput.value = todayIsoLocal();
    // Auto-select dinner after 14:30
    if (new Date().getHours() >= 15) {
      setMealSegment("aksam", false);
    }
  }
  const container = document.getElementById("menu-container");
  container.innerHTML = `<div class="skeleton-card"></div><div class="skeleton-card"></div>`;

  try {
    const data = await apiFetch(`/api/yemekhane?date=${encodeURIComponent(dateInput.value)}&refresh=${forceRefresh}`);
    state.menuData = data;
    renderMenu();
  } catch (err) {
    container.innerHTML = `<div class="empty-box">⚠️ ${escapeHtml(err.message)}</div>`;
  }
}

function setMealSegment(meal, shouldRender = true) {
  state.selectedMeal = meal;
  document.querySelectorAll(".seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.meal === meal);
  });
  if (shouldRender) renderMenu();
}

function renderMenu() {
  const container = document.getElementById("menu-container");
  if (!state.menuData) return;
  const block = state.menuData[state.selectedMeal];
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

  container.querySelectorAll(".meal-card").forEach((card) => {
    card.addEventListener("click", () => {
      const fid = card.dataset.foodId;
      const fname = card.dataset.foodName;
      if (fid) openFoodModal(fid, fname);
    });
  });
}

async function openFoodModal(foodId, foodName) {
  const modal = document.getElementById("food-modal");
  const title = document.getElementById("modal-food-title");
  const body = document.getElementById("modal-food-body");
  title.textContent = foodName;
  body.innerHTML = `<p class="muted-text">Besin değerleri yükleniyor...</p>`;
  modal.classList.remove("hidden");

  try {
    const details = await apiFetch(`/api/yemekhane/detay/${encodeURIComponent(foodId)}`);
    let html = "";
    if (details.allergens && details.allergens.length > 0) {
      html += `<div class="callout-card warning"><h3>⚠️ Alerjen Bilgisi</h3><p>${details.allergens.map(escapeHtml).join(", ")}</p></div>`;
    }
    if (details.nutrients && details.nutrients.length > 0) {
      html += details.nutrients
        .map(
          (n) => `<div class="nutrient-row"><span>${escapeHtml(n.label)}</span><strong>${escapeHtml(n.value)}</strong></div>`
        )
        .join("");
    } else {
      html += `<p class="muted-text">Bu yemek için detaylı besin tablosu girilmemiş.</p>`;
    }
    body.innerHTML = html;
  } catch (err) {
    body.innerHTML = `<p class="muted-text">Detay alınamadı: ${escapeHtml(err.message)}</p>`;
  }
}

/* ---------------- Grades (ÖBS & Ninova) ---------------- */

async function loadGrades() {
  try {
    const data = await apiFetch("/api/grades");
    document.getElementById("grades-no-creds").classList.toggle("hidden", data.has_credentials);
    renderGradesSnapshot(data.snapshot);
  } catch (err) {
    showToast(err.message);
  }
}

function renderGradesSnapshot(snap) {
  const listEl = document.getElementById("grades-list");
  document.getElementById("grades-semester-label").textContent = snap.semester_name || "Aktif Dönem (ÖBS + Ninova)";
  document.getElementById("grades-last-checked").textContent = formatTimeAgo(snap.last_checked);

  if (!snap.courses || snap.courses.length === 0) {
    listEl.innerHTML = `<div class="empty-box">📚 Henüz ders/not verisi çekilmedi. İTÜ hesabını bağladıysan <strong>"Şimdi Kontrol Et"</strong> butonuna dokun.</div>`;
    return;
  }

  listEl.innerHTML = snap.courses
    .map((c) => {
      const obsRows = (c.obs_items || []).map((it) => {
        const metaParts = [];
        if (it.weight) metaParts.push(`Katkı: %${it.weight}`);
        if (it.average) metaParts.push(`Ort: ${it.average}`);
        if (it.rank && it.student_count) metaParts.push(`Sıra: ${it.rank}/${it.student_count}`);
        return `
          <div class="grade-row">
            <div>
              <div class="grade-item-title"><span class="source-tag">ÖBS</span>${escapeHtml(it.name)}</div>
              ${metaParts.length ? `<div class="grade-item-meta">${escapeHtml(metaParts.join(" • "))}</div>` : ""}
            </div>
            <div class="grade-score ${it.has_grade ? "" : "pending"}">${it.has_grade ? escapeHtml(it.grade) : "Girilmedi"}</div>
          </div>
        `;
      });

      const ninRows = (c.ninova_items || []).map((it) => `
        <div class="grade-row">
          <div>
            <div class="grade-item-title"><span class="source-tag ninova">Ninova</span>${escapeHtml(it.name)}</div>
            ${it.description ? `<div class="grade-item-meta">${escapeHtml(it.description)}</div>` : ""}
          </div>
          <div class="grade-score ${it.has_grade ? "" : "pending"}">${it.has_grade ? escapeHtml(it.grade) : "-"}</div>
        </div>
      `);

      const allRows = [...obsRows, ...ninRows];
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
            ${allRows.length ? allRows.join("") : `<div class="muted-text">Henüz sınav veya ödev kalemi açılmamış.</div>`}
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

async function loadHalisaha() {
  try {
    const data = await apiFetch("/api/halisaha");
    document.getElementById("hali-no-creds").classList.toggle("hidden", data.has_credentials);

    const cfg = data.config;
    document.getElementById("hali-enabled-toggle").checked = Boolean(cfg.enabled);
    document.getElementById("hali-start-hour").value = String(cfg.start_hour);
    document.getElementById("hali-end-hour").value = String(cfg.end_hour);

    const activeDays = new Set(cfg.days || []);
    document.querySelectorAll(".day-pill").forEach((btn) => {
      btn.classList.toggle("active", activeDays.has(Number(btn.dataset.day)));
    });

    renderHalisahaStatus(data.status);
  } catch (err) {
    showToast(err.message);
  }
}

function renderHalisahaStatus(st) {
  const sub = document.getElementById("hali-last-checked");
  const box = document.getElementById("hali-slots-container");
  sub.textContent = formatTimeAgo(st && st.last_checked);

  if (!st || !st.last_checked) {
    box.innerHTML = `<div class="empty-box">⚽ Henüz tarama yapılmadı. Arka plan tarayıcısı aktif; hemen görmek için <strong>"Şimdi Tara"</strong> butonuna basabilirsin.</div>`;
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
        <span class="muted-text">(Taranan toplam dilim: ${st.total_slots_seen || 0}, filtre dışı boş: ${totalOther})</span><br/>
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
  return (
    window.navigator.standalone === true ||
    window.matchMedia("(display-mode: standalone)").matches
  );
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
  const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent);
  document.getElementById("ios-install-guide").classList.toggle("hidden", !(isIOS && !isStandaloneIOS()));

  try {
    const data = await apiFetch("/api/settings");
    state.vapidPublicKey = data.vapid_public_key;

    const badge = document.getElementById("cred-badge");
    if (data.has_credentials) {
      badge.textContent = `Bağlı: ${data.username}`;
      badge.className = "badge badge-ok";
      document.getElementById("itu-user").value = data.username;
      document.getElementById("itu-ogrno").value = data.student_no || "";
    } else {
      badge.textContent = "Kayıtlı Değil";
      badge.className = "badge badge-muted";
    }

    document.getElementById("ntfy-topic-input").value = data.ntfy_topic || "";
    updatePushStatusLabel(data.subscribers_count);
    renderNotificationHistory(data.notifications || []);
  } catch (err) {
    showToast(err.message);
  }
}

async function updatePushStatusLabel(serverCount) {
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

/* ---------------- Escaping Helpers ---------------- */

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

/* ---------------- Init & Event Listeners ---------------- */

async function bootstrap() {
  initHourSelects();

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker
      .register("/sw.js", { scope: "/" })
      .then((reg) => {
        state.swRegistration = reg;
      })
      .catch((e) => console.warn("SW register error:", e));
  }

  // Tab bar clicks
  document.querySelectorAll(".tab-item").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  // Meal segment clicks
  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => setMealSegment(btn.dataset.meal));
  });

  // Date navigation
  const dateInput = document.getElementById("menu-date-input");
  dateInput.value = todayIsoLocal();
  dateInput.addEventListener("change", () => loadMenu(false));
  document.getElementById("prev-day-btn").addEventListener("click", () => {
    dateInput.value = shiftIsoDate(dateInput.value || todayIsoLocal(), -1);
    loadMenu(false);
  });
  document.getElementById("next-day-btn").addEventListener("click", () => {
    dateInput.value = shiftIsoDate(dateInput.value || todayIsoLocal(), 1);
    loadMenu(false);
  });

  // Header refresh button
  document.getElementById("header-refresh-btn").addEventListener("click", async () => {
    const btn = document.getElementById("header-refresh-btn");
    btn.classList.add("spinning");
    try {
      if (state.activeTab === "yemekhane") await loadMenu(true);
      else if (state.activeTab === "grades") await loadGrades();
      else if (state.activeTab === "halisaha") await loadHalisaha();
      else if (state.activeTab === "settings") await loadSettings();
    } finally {
      setTimeout(() => btn.classList.remove("spinning"), 350);
    }
  });

  // Food modal close
  document.getElementById("close-modal-btn").addEventListener("click", () => {
    document.getElementById("food-modal").classList.add("hidden");
  });
  document.getElementById("food-modal").addEventListener("click", (e) => {
    if (e.target.id === "food-modal") e.currentTarget.classList.add("hidden");
  });

  // Check grades now
  document.getElementById("check-grades-now-btn").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Kontrol Ediliyor...";
    try {
      const data = await apiFetch("/api/grades/check", { method: "POST" });
      renderGradesSnapshot(data.snapshot);
      if (data.result.ok === false) {
        showToast(data.result.error || (data.result.errors || []).join(", "));
      } else if (data.result.baseline_created) {
        showToast(`✅ Mevcut ${data.result.total_graded_items} not kaydedildi! Yeni not girildiğinde bildirim gelecek.`);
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

  // Halı saha day pills & save config
  document.querySelectorAll(".day-pill").forEach((btn) => {
    btn.addEventListener("click", () => btn.classList.toggle("active"));
  });

  document.getElementById("save-hali-cfg-btn").addEventListener("click", async () => {
    const days = Array.from(document.querySelectorAll(".day-pill.active")).map((b) => Number(b.dataset.day));
    const enabled = document.getElementById("hali-enabled-toggle").checked;
    const start_hour = Number(document.getElementById("hali-start-hour").value);
    const end_hour = Number(document.getElementById("hali-end-hour").value);
    try {
      await apiFetch("/api/halisaha/config", {
        method: "POST",
        body: JSON.stringify({ enabled, days, start_hour, end_hour }),
      });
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

  // Push buttons
  document.getElementById("enable-push-btn").addEventListener("click", subscribeToPush);
  document.getElementById("test-push-btn").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/push/test", { method: "POST" });
      const d = res.delivery;
      if (d.sent_webpush > 0 || d.ntfy_sent) {
        showToast("🔔 Test bildirimi gönderildi!");
      } else {
        showToast("Henüz kayıtlı bildirim cihazı yok. Önce 'Bildirimleri Aç' butonuna dokun.");
      }
      loadSettings();
    } catch (err) {
      showToast(err.message);
    }
  });

  // Save ITU credentials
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
      loadSettings();
    } catch (err) {
      showToast(`❌ ${err.message}`, 4500);
    } finally {
      btn.disabled = false;
      btn.textContent = "Doğrula ve Kaydet";
    }
  });

  // Save ntfy topic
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

  // Unlock form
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
      loadMenu();
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  // Check initial auth & hash routing
  const auth = await fetch("/api/auth/status").then((r) => r.json()).catch(() => ({ unlocked: true }));
  if (auth.pin_required && !auth.unlocked) {
    const savedTok = localStorage.getItem("itu_cep_token");
    if (savedTok) {
      const retry = await fetch("/api/auth/status", { headers: { "X-App-Token": savedTok } })
        .then((r) => r.json())
        .catch(() => ({ unlocked: false }));
      if (!retry.unlocked) {
        document.getElementById("lock-screen").classList.remove("hidden");
        return;
      }
    } else {
      document.getElementById("lock-screen").classList.remove("hidden");
      return;
    }
  }

  const hashTab = (location.hash || "").replace("#", "");
  if (TAB_TITLES[hashTab]) {
    switchTab(hashTab);
  } else {
    loadMenu();
  }
}

document.addEventListener("DOMContentLoaded", bootstrap);
