# Sertifikatlar (2026-12-17)

Eski «sertifikat» dasturi (Django admin, `main_certificate`) o'rniga ERP'ning **Sertifikatlar** bo'limi. Raqamlash davom etadi: eski dasturdagi **1–319** o'zgarmay ko'chirilgan, yangi sertifikatlar **№ 320** dan boshlanadi (o'chirilgan raqam qayta berilmaydi).

## Sertifikat berish (Administrator, Administrator+Hisobchi, Filial menejeri, Bosh menejer, Admin)

1. **Qayerdan:** shartnoma sahifasi → «🎓 Sertifikat» (bitta talaba), guruh sahifasi → «🎓 Sertifikat» (butun guruh), yoki Sertifikatlar → «Qo'lda sertifikat berish» (ERPdan oldin o'qiganlar).
2. Ochilgan oynada ism familiya, kurs nomi va sana **avtomatik to'ldirilgan, lekin tahrirlanadi**. Ism talaba kartochkasidagi «ism familiya»dan olinadi. Kurs nomi ro'yxatdan tanlanadi yoki yoziladi. Sana — bugun.
3. Guruhda: hozir o'qiyotganlar va «Kursni tamomladi» deb to'xtatilganlar belgilangan; boshqa sabab bilan ketganlar va shu kurs bo'yicha sertifikat allaqachon berilganlar belgilanmagan.
4. Qatordagi **👁** — PDF ko'rinishi pastda chiqadi. Raqam hali yo'q («№ ___»).
5. **«✅ Tasdiqlash va raqam berish»** — raqamlar ketma-ket beriladi. Keyin PDF'ni ochish yoki yuklab olish mumkin (Sertifikatlar ro'yxatida ham).
6. «Talaba kartochkasidagi ism va familiyani ham shunga o'zgartirish» belgisi: ism tez to'g'rilanadi (birinchi so'z — ism, qolgani — familiya; sharif tegilmaydi). Belgilanmasa, faqat sertifikatdagi ism o'zgaradi — kartochka o'zgarmaydi.
7. Talabaga shu kurs bo'yicha sertifikat avval berilgan bo'lsa, tizim ogohlantiradi; «Ha» desangiz yangisi beriladi.

Berilgan sertifikatdagi ism va kurs **sertifikatning o'z nusxasi**: keyin talaba kartochkasi o'zgarsa ham, chiqarilgan sertifikat o'zgarmaydi.

## Tuzatish va o'chirish

Faqat **Admin va Bosh menejer** (Sertifikatlar ro'yxatida ✎ va 🗑). Raqam o'zgarmaydi, PDF yangi qiymatlar bilan qayta yasaladi. O'chirilgan raqam qayta berilmaydi, talaba botdan ham yuklab ololmaydi. Hammasi Audit tarixiga yoziladi.

## Telegram botdan yuklab olish (mijozlar boti)

Talaba yoki vasiy mijozlar botida (**@codialstudentbot**) menyudagi **«🎓 Sertifikat»** tugmasini bosadi:
- sertifikat bitta bo'lsa — PDF fayl darrov keladi;
- bir nechta bo'lsa (masalan bir necha farzand) — tanlash tugmalari chiqadi;
- tayyor bo'lmasa — «hozircha tayyor emas» deydi.

Faqat botga **ulangan** talabaning sertifikati chiqadi (boshqa odamniki hech qachon). Sertifikatni administrator «Tasdiqlash» bosgach tayyor hisoblanadi. Eski dasturdan ko'chirilgan 316 ta sertifikat talabaga bog'lanmagan (faqat matn), shuning uchun botda chiqmaydi — ularni administrator Sertifikatlar ro'yxatidan ochib beradi. Botga xabar o'zi yuborilmaydi (talaba tugmani o'zi bosadi).

## Texnik (dasturchi uchun)

- Kod: `backend/apps/certificates` (`models`, `pdf`, `services`, `views`), bot: `apps/clientbot/certs.py`, ekran: `frontend/assets/js/pages-certificates.js`. Bo'lim `certificates` (accounts/0018): Admin, Bosh menejer — to'liq; Filial menejeri, Administrator, Administrator+Hisobchi — ko'rish va berish; Asoschi — ko'rish.
- **Shablon va shriftlar git'ga kirmaydi** (shablonda direktor imzosi va muhri bor, repo ochiq). Ular `media/certificate_assets/` papkasida: `template.pdf`, `Gilroy-ExtraBold.ttf`, `Gilroy-Medium.ttf`, `SignikaNegative-Light.ttf`. O'rnatish: `python manage.py certificate_assets --from <papka>` (holat: buyruqni argumentsiz ishga tushiring). Yo'q bo'lsa, ekranda ogohlantirish chiqadi va raqam berilmaydi. Asl fayllar eski dastur reposida (`static/template.pdf`, `static/fonts/…`).
- PDF saqlanmaydi, har so'rovda yasaladi (`pypdf` + `reportlab`).
- Eski bazani ko'chirish: `python manage.py import_old_certificates --file db.sqlite3` (sinov), `--commit` bilan yoziladi; takror ishga tushirish xavfsiz. Ism va kurs matni o'zgartirilmaydi; kursi ERP kursiga aniq mos kelsa bog'lanadi.
- API: `/api/v1/certificates/` (ro'yxat), `prefill/`, `preview/`, `issue/`, `{id}/pdf/`, `summary/`.
