# Codial — doimiy ishlash moduli (Magisk)

Qabul telefoni root qilingach o'rnatiladi. Har yuklanishda: MIUI «fonda avtomatik ishga tushirish», fonda ishlash, batareya cheklovidan ozod qilish;
har daqiqada `uz.codial.calls` ishlayotganini tekshiradi, o'chirilgan bo'lsa `CallService`ni qayta yoqadi va jarayon ustuvorligini oshiradi.
Jurnal: `/data/local/tmp/codial_keepalive.log`.

O'rnatish (adb): `adb push codial-keepalive.zip /sdcard/Download/` → `adb shell su -c "magisk --install-module /sdcard/Download/codial-keepalive.zip"` → qayta yuklash.
Yig'ish: shu papkani zip qilish (`module.prop` ildizda; qatorlar oxiri LF bo'lishi shart).

**1.1 (2026-12-15):** modul asosiy qo'ng'iroq ilovasi (`android.app.role.DIALER`) Codial bo'lib turishini ham tekshiradi (har soatda va yuklanganda); 14.12 da telefon qayta yuklangach rol Google Phone'ga qaytib qolgan edi. O'chirish (Google Phone'ga qaytish): telefonda `touch /data/local/tmp/codial_no_dialer`, keyin rolni qaytaring: `cmd role add-role-holder --user 0 android.app.role.DIALER com.google.android.dialer 0`. Shu modul MIUI ruxsatlarini ham tiklaydi: 10008 (avtozapusk), 10021 (fonda oyna), 10020 (qulf ekrani ustida ko'rsatish — 15.12 da `ignore` edi, endi `allow`), 10017, 10002. **1.2:** MIUI ruxsatlari ilova qayta ishga tushirilganda ham tiklanadi (ilova yangilangach MIUI ularni «ignore»ga qaytaradi).

**1.3 (2026-12-26):** ilova MIUI «So'nggi ilovalar»ida qulflanadi (`settings system locked_apps`) — tozalash tugmasi (OneKeyClean) uni o'chirardi; jarayon tirik bo'lib `CallService` o'chgan bo'lsa ham qayta yoqiladi; avtozapusk (10008) o'chirilgan bo'lsa ruxsatlar bir soat kutmasdan tiklanadi.
