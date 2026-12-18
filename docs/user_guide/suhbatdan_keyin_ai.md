# Suhbatdan keyin AI taklifi

Qabul telefonida mijoz bilan gaplashib bo'lingach, AI suhbat yozuvini tinglaydi va bosh sahifadagi **«🤖 Suhbatdan keyin — tasdiqlang»** kartochkasiga yozuvni tayyorlab qo'yadi. Qo'lda yozish shart emas.

## Qanday ishlaydi
1. Telefon yozuvni ERP'ga yuklaydi (avvalgidek; ilovani o'zgartirish kerak emas). Keyin qo'ng'iroq tahlili ishlaydi (`call_coach --analyze`, cron har 3 daqiqada): Gemini yozuvni tinglab transkript yozadi, so'ng transkriptdan va'dalarni ajratadi — **lidga bog'langan qo'ng'iroqlarda shu matn chaqiruvining o'zida izoh, holat va vaqt taklifi ham olinadi**. Alohida Gemini chaqiruvi yo'q. Taklif odatda suhbatdan 5–10 daqiqa keyin tayyor bo'ladi.
2. Taklif faqat **lidga bog'langan, 15 soniyadan uzun, gaplashilgan** qo'ng'iroqlar uchun tayyorlanadi. Avtojavob va jim yozuvlar o'tkazib yuboriladi.
3. Kartochkada uchta tahrirlanadigan maydon bor:
   - **Izoh** — suhbatning lo'nda mazmuni (narx, kurs, vaqt, e'tiroz, kelishuv);
   - **Holat** — lid holati (suhbatdan aniq chiqsa taklif qilinadi, aks holda «o'zgarmasin»);
   - **Qayta bog'lanish sanasi va vaqti** — mijoz yoki administrator aytgan vaqt.
4. Tekshirib, kerak bo'lsa tuzatib **✅ Saqlash** bosiladi. Izoh lid kartochkasiga yoziladi, holat va vaqt yangilanadi (bot eslatmasi o'sha vaqtda ishlaydi). **❌ Rad etish** — hech narsa yozilmaydi.
5. **▶ Yozuv** tugmasi (faqat «Suhbat yozuvi» ruxsati borlarga) suhbatni eshittiradi. AI nimadan chiqarganini kartochkada «🤖» qatori ko'rsatadi.

Tasdiqlanmagan taklif 3 kundan keyin ro'yxatdan o'zi ketadi. Hammasi shu qoidalar bilan yoziladi: 1- va 8-holatda qayta bog'lanish vaqti majburiy va kelajakda bo'lishi kerak; lidni tahrirlash muddati odatdagidek.

## Maxfiylik
Gemini'ga suhbat **ovozi** (tahlil uchun) va **transkript** ketadi; lidning faqat holati va kursi qo'shiladi, ism va telefon raqami yuborilmaydi (suhbatning o'zida aytilgan bo'lishi mumkin). Holat va vaqt faqat iqtibosi transkriptda topilsa taklif qilinadi (uydirma bo'lmasin). O'chirish: serverda `AI_CALL_NOTES=0` (taklif), `CALL_COACH=0` (butun tahlil). Bepul Gemini tarifida ma'lumot modelni o'qitishga ishlatilishi mumkin — pullik tarif tavsiya etiladi.

## Texnik
`apps/calls/claims.py` (`NOTE_ADDON`, `normalize_note` — lidga bog'langan qo'ng'iroqda va'dalar bilan bir chaqiruvda `note`), `apps/calls/ai_notes.py` (`tick()` har daqiqada `run_bot` ichida — faqat bazadan taklif yasaydi, Gemini'siz; `apply`, `dismiss`), `CallSuggestion`, API `/call-suggestions/` (`apply`, `dismiss`, `stats`), ruxsat — «Lidlar» bo'limi (izoh yozish huquqi). `stats` — oxirgi 30 kunda nechta taklif tasdiqlandi va nechtasi tahrirsiz. Tahlil `CALL_COACH=1` bo'lishi shart; 15 soniyadan qisqa (`CALL_COACH_MIN_SECONDS`, 30) suhbatlar tahlil qilinmaydi.
