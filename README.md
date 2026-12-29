# 🐝 İTÜ Cep (iPhone PWA + 7/24 Bulut Takipçisi)

İTÜ Mobil'in hantallığını ortadan kaldıran, iPhone'da ana ekrana kurularak kilit ekranına **gerçek anlık bildirim (Web Push)** gönderen kişisel İTÜ öğrenci uygulaması.

## Özellikler (Faz 1 - MVP)
- **🍲 Yemekhane Menüleri:** Öğle ve akşam yemeği menüleri, alerjen uyarıları ve yemeğe tıklayınca açılan detaylı kalori/besin tablosu.
- **📊 ÖBS (Kepler) & Ninova Not Bildirimi:** İki sistemi birden tarar; yeni bir sınav, ödev veya harf notu girildiğinde (veya güncellendiğinde) ders kodu, sınav adı, notun ve sınıf ortalamasıyla anında bildirim gönderir.
- **⚽ Ayazağa Halı Saha Alarmı:** İTÜ KampüsKart sistemine Tek Şifre (`girisv3`) ile bağlanarak seçtiğin gün ve saat aralığında boş kontenjan açıldığı saniye bildirim atar.

---

## 💻 1. Bilgisayarda Hızlı Test
```powershell
cd C:\Users\iludo\.gemini\antigravity\scratch\itu-mobil-pwa
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\uvicorn app.main:app --reload --port 8000
```
Tarayıcıdan `http://localhost:8000` adresini açabilirsin.

---

## ☁️ 2. Ücretsiz 7/24 Bulut Kurulumu (Kredi Kartsız)

Bilgisayarını açık tutmadan 7/24 çalışması için 3 ücretsiz servisi birbirine bağlıyoruz:

### Adım A — Ücretsiz Kalıcı Veritabanı (Neon.tech)
*(Render'ın ücretsiz sunucusu yeniden başladığında bildirim aboneliklerinin ve eski not kayıtlarının silinmemesi için)*
1. [neon.tech](https://neon.tech) adresinden ücretsiz hesap aç ve yeni bir proje oluştur.
2. Ekranda verilen `postgresql://...` ile başlayan bağlantı adresini (**Connection String**) kopyala.

### Adım B — Ücretsiz Sunucu (Render.com)
1. Bu klasörü GitHub'da **Private (Gizli)** bir repoya yükle.
2. [render.com](https://render.com) üzerinde **New -> Web Service** seçip gizli GitHub reponu bağla (**Free** planı seç).
3. **Environment Variables** kısmına şunları ekle:
   - `APP_PIN`: Uygulamayı açarken sorulacak kişisel PIN kodun (örn: `1923` veya `7391`)
   - `APP_SECRET`: Uzun rastgele bir şifreleme anahtarı (örn: `itu-cep-gizli-anahtar-2026-xyz987`)
   - `CRON_SECRET`: Dış tetikleyici şifresi (örn: `cron-tetik-4512`)
   - `DATABASE_URL`: Adım A'da Neon'dan kopyaladığın `postgresql://...` adresi
4. Deploy bittiğinde sana `https://itu-cep-xxxx.onrender.com` gibi bir `HTTPS` adresi verecek.

### Adım C — 7/24 Uyanık Tutma & Tarama (cron-job.org)
*(Render ücretsiz planda 15 dk istek gelmezse uyur; bunu 2 dakikada bir dürterek hem uyanık tutuyoruz hem de sahayı/notları taratıyoruz)*
1. [cron-job.org](https://cron-job.org) adresinden ücretsiz hesap aç ve **Create Cronjob** de.
2. **URL:** `https://SENIN-ADRESIN.onrender.com/api/cron/tick?secret=SENIN_CRON_SECRET_DEGERIN`
3. **Execution schedule:** **Every 2 minutes** (Her 2 dakikada bir) seçip kaydet.

---

## 📱 3. iPhone'a Kurulum ve Bildirimleri Açma
1. iPhone'da **Safari** ile `https://SENIN-ADRESIN.onrender.com` adresine gir ve belirlediğin `APP_PIN` kodunu yaz.
2. Alt ortadaki **Paylaş** (`↑`) butonuna dokun -> **"Ana Ekrana Ekle"** (`Add to Home Screen`) seçeneğine bas.
3. Safari'yi kapatıp iPhone ana ekranına gelen **İTÜ Cep** ikonuna dokunarak uygulamayı aç.
4. Sağ alttaki **Ayarlar** sekmesine geç:
   - **"Bu iPhone'da Bildirimleri Aç"** butonuna dokunup bildirim iznini onayla ve **"Test Bildirimi Gönder"** ile kilit ekranı bildirimini test et.
   - **İTÜ Tek Şifre Hesabın** bölümünden İTÜ kullanıcı adı ve şifreni girip **Doğrula ve Kaydet**'e bas.
