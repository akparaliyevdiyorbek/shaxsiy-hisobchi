# Shaxsiy Hisobchi (`@shaxsiyhisobchi31_bot`)

Telegram bot + Telegram Mini App shaxsiy kirim va chiqimlarni yuritish, natijalarni ko'rish va Excel (`.xlsx`) yuklab olish uchun.

## Imkoniyatlar

- **Telegram bot**:
  - Doimiy **2 ta tugma**: `📥 Kirim` va `📤 Chiqim`
  - Tugma bosilganda **"Nima uchun?"** -> **"Qancha summa?"** -> **"✅ Saqlandi!"**
  - `/excel` buyrug'i bilan to'g'ridan-to'g'ri chatga `.xlsx` hisobot yuboradi
- **Telegram Mini App**:
  - Telegram `initData` orqali avtomatik kiradi (Google/parol so'ramaydi)
  - **Natija**: Jami kirim, Jami chiqim, Qoldiq va sabablar bo'yicha foizli ko'rsatkichlar
  - **Barcha yozuvlar jadvali**: oy va tur (`Hammasi` / `Kirim` / `Chiqim`) bo'yicha filtr, qo'shish va o'chirish
  - **Excel (`.xlsx`)**: yuklab olish yoki Telegram chatga yuborish

## Lokal ishga tushirish

1. `.env.example` dan `.env` yarating:
   ```powershell
   Copy-Item .env.example .env
   ```
2. `.env` ichida `BOT_TOKEN` va `MINI_APP_URL` ni kiriting.
3. Ishga tushirish:
   ```powershell
   python -m pip install -r requirements.txt
   python -u main.py
   ```

## Doimiy (24/7) serverga joylash

### A) Railway (eng oson usul)
1. Loyihani GitHub repositoriyasiga yuklang (`.gitignore` `.env` va `data/` ni avtomatik yashiradi).
2. [railway.app](https://railway.app) da **New Project -> Deploy from GitHub repo** ni tanlang.
3. **Settings -> Networking -> Generate Domain** tugmasini bosing (HTTPS manzil chiqadi).
4. **Volumes -> Add Volume** qo'shing, Mount Path: `/data`.
5. **Variables** bo'limiga quyidagilarni kiriting:
   - `BOT_TOKEN` = `@BotFather` tokeni
   - `DB_PATH` = `/data/hisobchi.db`
   *(Railway'da `MINI_APP_URL` ni yozmasangiz ham `RAILWAY_PUBLIC_DOMAIN` avtomatik olinadi.)*
6. **Muhim:** Serverda ishga tushganidan keyin kompyuteringizdagi `main.py` ni to'xtating (bitta bot tokeni bilan bir vaqtda ikki joydan polling bo'lmasligi uchun).

### B) Ubuntu VPS (systemd + Caddy HTTPS)
1. Fayllarni `/opt/hisobchi` ga joylang, `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`.
2. `/opt/hisobchi/.env` da `BOT_TOKEN=...`, `MINI_APP_URL=https://sizning-domeningiz` yozing.
3. `systemd` servisi bilan `python -u main.py` ni doimiy yurgizing va `caddy` orqali `reverse_proxy 127.0.0.1:8080` bilan avtomatik HTTPS bering.
