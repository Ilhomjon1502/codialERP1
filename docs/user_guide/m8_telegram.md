# Telegram bot (M8)

## Sozlash (bir marta, administrator)

1. Telegram'da **@BotFather** → `/newbot` → nom (masalan «Codial ERP») va username (`..._bot` bilan tugaydi) → bot **token** beradi.
2. Serverda: `bash /srv/codial-test/deploy/set-telegram.sh` → tokenni qo'ying (ekranda qolmaydi). Skript tokenni tekshiradi va botni ishga tushiradi.
   Tokenni chatga yoki boshqa joyga yozmang.

## Xodim akkauntini bog'lash

Tizimda o'ng yuqoridagi ismingiz → **✈️ Telegram** → «bog'lash havolasi»ni bosing (yoki botga oynadagi kodni yuboring). Bot «✅ Bog'landi» deydi.
Kod bir martalik. Uzish — shu oynada «Bog'lanishni uzish» yoki botga `/stop`.

## Qaysi xabarlar keladi

Har bir xodim o'zi belgilagan xabarlarni oladi — faqat tizimda ko'rish huquqi bor bo'limlar bo'yicha va o'z filiali doirasida.
Hali hech narsa tanlamagan xodimga standart holda quyidagilar keladi:

| Xabar | Standart holda kimga |
|---|---|
| Yangi lid | Filial administratorlari, Bosh menejer, Filial menejeri |
| Tasdiq kutayotgan chegirma yoki naqdsiz to'lov | Bosh menejer, Filial menejeri |
| Tasdiq kutayotgan o'tkazma | Qabul qiluvchi g'azna mas'ullari |
| Qoldirilgan dars so'rovi («Darsni yetkazdim») | Bosh menejer, Filial menejeri, administratorlar |
| Dars boshlanganiga 30 daqiqa bo'ldi, davomat olinmagan | Guruh ustozi va administratorlar (guruhga kuniga bir marta) |
| **Dars boshlandi — davomat olish vaqti** (dars boshlanishi bilan, 1 daqiqa aniqlikda; davomat olingan bo'lsa yuborilmaydi), havola bilan | Guruh ustozi |
| **Ertalabki ish rejasi (8:30)**: olinadigan to'lovlar (bugun darsi bor guruhlardagi qarzdorlar, dars vaqti bo'yicha), bugun sinov darsiga keladiganlar, kelmaganlar bilan bog'lanish (7 kun), qayta bog'lanish kerak lidlar, kecha davomati olinmagan guruhlar — filial bo'yicha | Administrator+Hisobchi (Administrator, menejerlar o'zi yoqishi mumkin) |
| Kunlik hisobot (har kuni 19:00): to'lovlar, faol shartnomalar kurslar bo'yicha, lidlar holat va kurs bo'yicha, bugungi xarajatlar kategoriya bo'yicha, davomat, g'azna qoldiqlari, tizim auditi (kim nima qildi, nima o'chirildi) | Bosh menejer (faqat audit huquqi bor xodimlar — Admin, Bosh menejer) |

«✈️ Telegram» oynasida har bir xabar turini yoqish yoki o'chirish mumkin. Ustoz «Davomat olinmagan» xabarini faqat o'z guruhlari bo'yicha oladi.

## Texnik

Xabar avval bazadagi navbatga yoziladi, `bot` jarayoni har ~20 soniyada yuboradi (Telegram ishlamasa 5 marta qayta urinadi).
Davomat eslatmasi — cron har 10 daqiqada (`notify_attendance`), kechikish `.env` dagi `TELEGRAM_ATTENDANCE_DELAY_MIN` (standart 30).
Kunlik hisobot — cron 19:00 (`daily_report`; ko'rib chiqish: `daily_report --print`). Bot xotirasi 200 MB bilan cheklangan.

## Botda davomat olish (Mini App, 2026-10-14)

- «🔔 Dars vaqti — davomatni oling» xabari ostida **«📋 Davomat olish»** tugmasi bor. Uni bossangiz, o'sha guruhning davomat sahifasi Telegram ichida ochiladi. Ustoz parol kiritmaydi.
- Bot menyusida (yozish maydoni yonida) doimiy **«Davomat»** tugmasi bor: bugungi dars avtomatik tanlanadi.
- Kirish shartlari:
  - xodim akkauntini botga bog'lagan bo'lishi kerak (profil → «✈️ Telegram»);
  - xodim «Faol» holatida bo'lishi kerak.

  Bog'lanmagan bo'lsa, «akkauntingiz bog'lanmagan» degan xabar chiqadi.
- Qoidalar saytdagidek: ustoz faqat bugungi va faqat o'z guruhlarining davomatini oladi.
- Telefondagi va kompyuterdagi Telegram ilovasida ishlaydi. Brauzerdagi Telegram Web'da ochilmaydi, chunki xavfsizlik uchun sayt boshqa sayt ichiga joylashtirilishini taqiqlaydi.
- Texnik: Telegram imzosi (`initData`, HMAC) bot tokeni bilan tekshiriladi va 24 soat amal qiladi (`apps/notifications/webapp.py`, `POST /api/v1/auth/telegram/`). Har bir kirish auditga «Telegram Mini App» deb yoziladi.

## Asoschi: qisqa kunlik hisobot (2026-10-25)

**Asoschi** roli bor xodim saytda **hamma bo'limni va hamma filialni ko'radi** (faqat ko'rish: hech narsani o'zgartira olmaydi), Telegram botga esa faqat har kuni 19:00 da **qisqa hisobot** va unga qo'shimcha bitta **qo'ng'iroqlar xulosasi** (2026-12-26; `suhbat_yozuvi.md`) keladi — boshqa hech qanday xabar (tasdiq, yangi lid, topshiriq, SMS muammosi va h.k.) bormaydi.
Hisobotda: to'lovlar, faol shartnomalar (kurslar bo'yicha), lidlar (bugun yangi, ochiq, jami, bugun holati o'zgarganlar), qo'ng'iroqlar (bitta qator), xarajatlar, davomat, g'azna qoldiqlari. **Tizim auditi, lid va qo'ng'iroq tafsilotlari yo'q.** Bosh menejerning to'liq hisoboti o'zgarmagan.

- Rolni faqat Admin tayinlaydi (Sozlamalar → Foydalanuvchilar). Saytga kirish uchun pochta va parol kerak (parol havolasi pochtaga boradi); pochtasiz asoschi faqat botdan hisobot oladi.
- Botga ulash: xodimda Telegram bog'lash kodi bo'ladi (Admin serverdan oladi yoki xodim tizimga kirib «Telegram» oynasidan oladi) va `/start KOD` yoziladi.
- Ko'rib chiqish: `python manage.py daily_report --print --short`.

## Davomat olindi — kelmaganlar ro'yxati (2026-10-31)

Ustoz (yoki menejer) bugungi davomatda **hamma talabani** belgilab bo'lgach, umumiy chatga (Codial admin) guruh bo'yicha bir marta
«📞 Ota-onalarga SMS bormasligi uchun kelmaganlar bilan bog'laning» xabari keladi: guruh, vaqt va **faqat «Besabab»** talabalar
(ism, telefonlari, izoh). Besabab bo'lmasa xabar kelmaydi; o'tgan sanani tuzatish xabar yubormaydi.
Kelmagan bilan gaplashgach, davomat → «Kelmaganlar» da holatini «Gaplashildi» qiling — «Sababsiz kelmagan» SMS qoidasi (yoqilgan bo'lsa)
shu talabaga SMS yubormaydi.

## Umumiy chat (Codial admin) xabarlarini sozlash

Admin va Bosh menejer: ism → «✈️ Telegram» oynasining pastida «Umumiy chat: …» — qaysi xabar turlari shu chatga borishini belgilang va «Saqlash».
