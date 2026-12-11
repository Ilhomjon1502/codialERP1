# Codial — doimiy ishlash moduli (Magisk)

Qabul telefoni root qilingach o'rnatiladi. Har yuklanishda: MIUI «fonda avtomatik ishga tushirish», fonda ishlash, batareya cheklovidan ozod qilish;
har daqiqada `uz.codial.calls` ishlayotganini tekshiradi, o'chirilgan bo'lsa `CallService`ni qayta yoqadi va jarayon ustuvorligini oshiradi.
Jurnal: `/data/local/tmp/codial_keepalive.log`.

O'rnatish (adb): `adb push codial-keepalive.zip /sdcard/Download/` → `adb shell su -c "magisk --install-module /sdcard/Download/codial-keepalive.zip"` → qayta yuklash.
Yig'ish: shu papkani zip qilish (`module.prop` ildizda; qatorlar oxiri LF bo'lishi shart).
