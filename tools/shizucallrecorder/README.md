# Codial qo'ng'iroqlar 3.x — birlashgan Android ilova (2026-11-20)

Bitta ilova (`uz.codial.calls`): **Codial ERP qo'ng'iroqlar/SMS** (eski `android/` ilovasi, Java) + **suhbat yozuvchi** ([ShizuCallRecorder](https://github.com/kitsumed/ShizuCallRecorder) v2.0.0, GPLv3, Kotlin) + to'liq o'zbekcha interfeys.
Telefonda faqat ikkita ilova qoladi: bu ilova va **Shizuku** (`moe.shizuku.privileged.api`). Asos — ShizuCallRecorder loyihasi, unga Codial kodi qo'shilgan; `applicationId = uz.codial.calls` (eski Codial ilovaning ustiga yangilanadi, ERP bilan ulanish saqlanadi).

## 6.0 — root (2026-12-08)

Root bo'lsa yozuvchi `integrations/root/RootConnectionManager.kt` (libsu `RootService`, o'sha `ShellService`) orqali; aks holda Shizuku. `uz/codial/calls/RootSetup.java` — MIUI ruxsatlari root bilan; `RecorderWatch` root holatini ham tekshiradi. Doimiy ishlash — `tools/codial-root-module` (Magisk moduli). Gradle: jitpack faqat `com.github.topjohnwu.libsu` uchun.

## 5.0 — Google «Telefon» ko'rinishi (2026-11-27)

`uz/codial/calls/phone/` Compose'da: `DialerActivity.kt`, `DialerScreens.kt` (So'nggilar + «Javobsiz» filtri, Kontaktlar, qidiruv, raqam sahifasi, klaviatura takliflari bilan), `InCallActivity.kt`, `PhoneData.kt` (jurnal, kontaktlar, ERP `names/`, `search/`, `lookup/`), `Theme.kt`. Eski `DialerActivity.java`, `InCallActivity.java`, `Ui.java` olib tashlandi.

## 4.1 — yozuvchi nazorati (2026-11-26)

`uz/codial/calls/RecorderWatch.java`: `CallService` Shizuku'ni muntazam (va binder o'lishi bilan) tekshiradi; o'chgan bo'lsa telefonda ovozli bildirishnoma va `GET /api/v1/calls/ping/?recorder=down` (tiklansa `ok`).

## 4.0 — asosiy qo'ng'iroq ilovasi va ERP kartasi (2026-11-25)

Ilova **asosiy qo'ng'iroq ilovasi** bo'la oladi (`uz/codial/calls/phone/`: `CodialInCallService`, `InCallActivity`, `DialerActivity`, `PhoneActionReceiver`). Qo'ng'iroq ekranida server tuzgan karta chiqadi (`GET /api/v1/calls/lookup/?phone=`, `backend/apps/calls/lookup.py`: o'quvchi/ota-ona/lid/Instagram navbati, kurs, holat, sinov darsi, guruh, qarz belgisi, nechanchi bog'lanish). Yoqish: ilovada «Asosiy qo'ng'iroq ilovasi qilish». Orqaga qaytish: Sozlamalar → Ilovalar → Standart ilovalar → Telefon → Google «Telefon». Xato bo'lib qo'ng'iroq ekrani chiqmasa — darhol shu yo'l bilan qaytiladi. Shizuku ilovaga qo'shilmagan (root rejalashtirilgan).

## Fayllar
- `codial.patch` — ShizuCallRecorder v2.0.0 ustiga bizning o'zgarishlar (Codial Java kodi `app/src/main/java/uz/codial/calls/`, manifest, versiya, tuzatishlar).
- `strings-uz.xml` — o'zbekcha `app/src/main/res/values/strings.xml`; boshqa `values-*` papkalar o'chiriladi (ilova faqat o'zbekcha).

## 6.1 — qotgan oqim nazorati (2026-12-15)
Qabul telefonida (Redmi Note 8, Android 11) suhbat yozuvi ba'zan boshidan 1–3 soniyadan keyin to'xtab qolardi (12.12 da 4 ta, 14.12 da 4 ta; suhbat 18–193 s edi). Jurnaldan: yozuvchi qo'ng'iroq oxirigacha «ishlab» turgan, lekin `AudioRecord.read()` ma'lumot bermay qotgan; xato kodi kelmagani uchun `recoverCapture` ishga tushmagan. Karnay/quloq almashishi sabab emas (kiruvchi qo'ng'iroqda yo'l o'zgarmagan, baribir uzilgan).
`ShellRecordingEngine`: **watchdog** — oqimdan 1,5 s ma'lumot kelmasa (yoki `read()` 0 bayt qaytarsa) bloklangan `read()` `interruptRead()` bilan uyg'otiladi, oqim(lar) qayta ochiladi (`recoverWithSilence`), uzilgan vaqt **jimlik bloklari** bilan to'ldiriladi (yozuv uzunligi suhbatga teng, keyingi gaplar o'z vaqtida). Ketma-ket qotishda kutish 1,5 → 3 → 6 … 30 s gacha oshadi (10 s barqaror oqsa asliga qaytadi). `IAudioCapture.interruptRead()` (`AudioRecordCapture`, `AudioPlaybackCapture`).
Telefonda tekshirish: yozuvchi jurnali (`logging_enabled`, `/data/data/uz.codial.calls/cache/app_debug.log`) da «Watchdog: no audio data…» va «Audio capture resumed; N ms gap…» qatorlari.

## 6.2 — doimiy yozuv va yozuv ko'rsatkichi (2026-12-15, buyurtmachi so'rovi)
- **Yozuvni to'xtatib bo'lmaydi:** avto-yozish (kiruvchi va chiquvchi) va kontaktni chetlab o'tish sozlamalari kodda majburiy (`AppPreferences`: doim yoqiq / «chetlab o'tilmaydi»); pauza/davom ettirish e'tiborga olinmaydi, bildirishnomada tugma yo'q; `ACTION_STOP_RECORDING` faqat qo'ng'iroq tugaganda (`EXTRA_CALL_ENDED`, `RecordingDecisionEngine.endRecordingSession`) qabul qilinadi.
- **Uzilsa avtomatik qayta boshlanadi** (`RecordingForegroundService`): sessiya xatosi, root/Shizuku xizmati uzilishi yoki ishga tushirish xatosida xizmat to'xtamaydi — `sessionLost` faylni yopadi (juda qisqa, <2 KB fayl o'chiriladi) va qo'ng'iroq davom etayotgan bo'lsa yangi yozuv (yangi fayl) boshlanadi. Nazoratchi (supervisor) har 2 s tekshiradi: yozuv yo'q bo'lsa qayta boshlaydi; qo'ng'iroq tugagani haqida xabar kelmasa ham, 3 tik (6 s) `IDLE` bo'lsa o'zi yakunlaydi. Tez yiqilsa (5 s ichida) qayta urinish 2 s kutadi.
- **Qo'ng'iroq ekrani ko'rsatkichi** (`phone/RecState.java`, `InCallActivity.RecBadge`): qizil miltillovchi nuqta «Yozilmoqda · mm:ss», sariq «Yozuv qayta ulanmoqda…» / «Yozuv boshlanmoqda…», kulrang «Yozuv yo'q» (javobdan/terishdan 4 s o'tgan bo'lsa). Holat engine'dan keladi: `IRecordingCallback.onRecordingStatus` (0 normal, 1 qayta ulanmoqda). Qo'ng'iroq bildirishnomasida ham («● Yozilmoqda · …»).
- Bir qo'ng'iroqda uzilish bo'lsa bir nechta fayl chiqadi; serverda uzunrog'i asosiy bo'ladi, qolganlari qo'ng'iroq yozuvlari ro'yxatida turadi.

## 6.3 — bitta ikonka (2026-12-15)
Telefonda bitta ilovaning ikkita ikonkasi turardi: «Codial qo'ng'iroqlar» (sozlash/ulash ekrani, `MainActivity`) va «Codial telefon» (terish oynasi, `DialerActivity`). Endi ikonka bitta — **Codial qo'ng'iroqlar** (`DialerActivity`). Sozlash ekraniga terish oynasidagi ⋮ → «Ilova sozlamalari» orqali kiriladi; ERP'ga ulanmagan bo'lsa (`MainActivity.needsSetup`) terish oynasi sozlashni o'zi ochadi. `MainActivity` endi `exported=false` (faqat ilova ichidan). Ish stolidagi eski ikonka yorlig'i yo'qoladi — kerak bo'lsa yangisini qo'ying.

## 6.4–6.6 (2026-12-18)
Terish ilovasida suhbat yozuvini tinglash (`phone/Playback.kt`, `PhoneData.kt`, `DialerScreens.kt`).

## 6.7 — yuklash jim to'xtab qolmasin (2026-12-26)
22.12 da «Papkani uzish» tugmasi `rec_tree` ni bo'shatgan va yozuvlar 4 kun ERP'ga yuklanmagan (telefonda to'liq turgan). Endi:
- tugma yo'q; `Prefs.recTree()` bo'sh bo'lsa yozuvchining papkasini (`AppPreferences.getRecordingFolderUri`) qaytaradi; `recSetTree` qayta tanlanganda `rec_since` ni o'zgartirmaydi;
- `Recordings.stuck` + `RecorderWatch.uploadCheck` (10 daqiqada bir): papka/ruxsat yo'q yoki yozuv 30 daqiqadan beri navbatda bo'lsa telefonda «Yozuvlar ERP'ga yuklanmayapti» bildirishnomasi;
- `MAX_AGE_MS` 30 kun, `REC_DONE_MAX` 3000, `MAX_FILES` 20 000 — papka kattalashganda eski fayllar qayta yuklanmaydi va yangilari ro'yxatdan tushib qolmaydi;
- `RootConnectionManager`: qo'ng'iroq tugagandagi odatiy uzilish jurnalda «kutilmaganda uzildi» deb yozilmaydi.

Tashxis: telefonda `su -c 'cat /data/data/uz.codial.calls/shared_prefs/codial_calls.xml'` (`rec_tree`, `rec_since`, `rec_last_at`, `rec_error`).

## 6.8 — uyquda ham ishlaydi, SMS yo'qolmaydi (2026-12-26)
- `Tick.java`: `AlarmManager.setExactAndAllowWhileIdle` zanjiri. `CallService` dagi `Handler.postDelayed` protsessor uxlaganda to'xtaydi (server jurnalida 15–60 daqiqalik jimlik) — budilnik uyg'otadi, SMS navbati, 10 daqiqada bir qo'ng'iroqlar/kelgan SMS/yozuvlar/nazoratni bajaradi va wakelock'ni darhol qo'yib yuboradi.
- `Prefs.smsOut*`, `SmsSender.resume`: olingan SMS avval telefonga yoziladi. Natijasi 5 daqiqada kelmagani «Yuborilgan» papkasida bo'lsa — yuborildi, bo'lmasa bir marta qayta yuboriladi; 25 daqiqadan eskisi — xato.
- `CallService.alive()`: jarayon tirik, xizmat o'chgan holat ham aniqlanadi. Ping'da `battery`, `charging` (6.8.1: kabel ulangani `EXTRA_PLUGGED` dan; `isCharging()` ulangandan keyin ham bir muddat false qaytaradi).
- Tekshirish: `dumpsys alarm | grep Tick`; o'chish sabablari — `dumpsys activity exit-info uz.codial.calls`, `getprop persist.sys.boot.reason.history` (`shutdown,battery`).

## Tuzatishlar (nima uchun kerak bo'lgan)
1. **Karnay/quloq almashganda yozuv uzilishi** (`ShellRecordingEngine.recoverCapture`): Android AudioRecord'ni uzadi va o'zi qayta ocholmaydi (`createRecord ... getInputForAttr -1`); oqim(lar) noldan qayta ochiladi. Ikkala oqim ham qayta ochiladi (Android tiklagani jim qaytaradi).
2. **Ekran qulfi (swipe) yopiq turganda yozuv boshlanmasligi**: Android 11 da yozuv shell'ning «ko'rinadigan oynasi»ga tayanadi, qulf ustida u ko'rinmaydi (`recording not allowed for uid 2000`). `CallReceiver` jiringlash/javobda ekranni yoqadi va `UnlockActivity` bilan qulfni yechadi (+ to'liq ekranli bildirishnoma zaxirasi). `AudioRecordCapture`: urinish 25 × 200 ms.
4. **Qo'ng'iroq davomida oraliq yozuv yuklanmaydi** (3.4, `Recordings.run`): telefon yozuv davom etayotganda uni bir necha marta yuklasa, ERP/guruhga qisqa nusxa ketardi; endi faqat qo'ng'iroq tugagach to'liq fayl yuklanadi.
3. **Doimiy xizmat** (`CallService`) jarayonni tirik saqlaydi — MIUI uni qo'ng'iroq jiringlayotganda o'ldirmaydi, kiruvchi qo'ng'iroqda yozuv javobdan ~4 s keyin boshlanadi.

## Yig'ish (Windows, foydalanuvchi Terminalida)
```
git clone --branch v2.0.0 https://github.com/kitsumed/ShizuCallRecorder.git src
cd src && git apply ../codial.patch && cp ../strings-uz.xml app/src/main/res/values/strings.xml
rm -rf app/src/main/res/values-[a-z]*   # values/ dan tashqari hammasi
# local.properties: sdk.dir=...; Gradle 9.8.2 (services.gradle.org), JDK 17+ (Android Studio jbr), compileSdk 37 (Gradle o'zi o'rnatadi)
gradle assembleDebug   # app/build/outputs/apk/debug/app-debug.apk (~66 MB)
```
Debug kalit (`~/.android/debug.keystore`) bilan imzolanadi — eski Codial ilova ham shu kompyuterda shu kalit bilan edi, shuning uchun yangilanadi. Boshqa kompyuterda yig'ilsa — eskisini o'chirib qayta ulash kerak. `versionCode`/`versionName`ni har yig'ishda oshiring.

## Telefon sozlamalari (MIUI, Redmi Note 8 / Android 11) — HAR o'rnatish/yangilashdan keyin tekshiring
1. **Xavfsizlik → Ruxsatlar → Fonda avtomatik ishga tushirish → Codial qo'ng'iroqlar: yoqiq** (MIUI o'rnatganda o'chiradi; usiz qo'ng'iroqda ilova uyg'onmaydi: `process is not permitted to auto start`).
2. Ilova → «Yozuvchi sozlamalari»: **Kiruvchi** va **Chiquvchi qo'ng'iroqlarni avtomatik yozish** — yoqiq; audio manba — **«Qo'ng'iroq ovozi»** (ikkala tomon; «Uplink+Downlink» narigi tomonni yozmagan); yozuv papkasi — «Yozuvlar».
3. Shizuku ishlayotgan bo'lsin («Shizuku is running»); ilovaga Shizuku ruxsati berilgan. USB ulash/uzish yoki telefonni qayta yoqish Shizuku'ni o'chiradi — «Simsiz nosozlikni tuzatish» orqali qayta yoqing.
4. Batareya tejash: «Cheklovlarsiz»; «So'nggi ilovalar»da ilovani qulflang (🔒).
5. Ekran qulfi parolsiz (swipe) bo'lsin — parol/barmoq izi bo'lsa qulfni yechib bo'lmaydi.

Nosozlik bo'lsa: serverdagi `rec_watch` 15 s+ suhbat yozuvi 5 daqiqada kelmasa/qisqa bo'lsa Telegram'ga ogohlantirish yuboradi (Administrator, Administrator+Hisobchi, Bosh menejer).
